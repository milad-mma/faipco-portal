"""Intersect observed Android connectivity with real time-clock punches in Tehran."""
import asyncio
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import jdatetime
from sqlalchemy import select

from app.models.employee import Employee
from app.models.leave_request import LeaveRequestMapping
from app.models.presence_session import PresenceSession
from app.models.site import AttendanceMapping, AttendanceMappingMode, DbType, SiteConnection
from app.services import monthly_attendance_service as raw, kara_attendance_overlay as kara
from app.services.kara_schema import KaraNames

TZ = ZoneInfo("Asia/Tehran")
UTC = timezone.utc


def day_key(at):
    d = jdatetime.date.fromgregorian(date=at.astimezone(TZ).date())
    return d.year * 10000 + d.month * 100 + d.day


def stamp(day, hhmm):
    y, md = divmod(int(day), 10000)
    d = jdatetime.date(y, md // 100, md % 100).togregorian()
    h, m = divmod(int(hhmm), 100)
    if not 0 <= h < 48 or m >= 60:
        raise ValueError("Invalid clock time")
    return (datetime.combine(d, time.min, TZ) + timedelta(hours=h, minutes=m)).astimezone(UTC)


def windows(rows, calendar, paired, now):
    """Intervals are half-open. A schedule alone never proves attendance."""
    shifts = []
    for day, (a, b) in sorted(calendar.get("shift_times", {}).items()):
        start, stop = stamp(day, a), stamp(day, b)
        if stop < start:
            stop += timedelta(days=1)
        if start < stop <= start + timedelta(days=1):
            shifts.append((day, start, stop))
    result = []

    def add(a, b, start, stop):
        a, b = max(a, start), min(b, stop, now)
        if a < b:
            result.append((a, b, start.astimezone(TZ).date(), stop))

    if paired:
        for r in rows:
            if r.get("EnterDate") is None or r.get("EnterTime") is None:
                continue
            a = stamp(r["EnterDate"], r["EnterTime"])
            b = (stamp(r["ExitDate"], r["ExitTime"])
                 if r.get("ExitDate") is not None and r.get("ExitTime") is not None else None)
            if not shifts and b and a < b <= a + timedelta(days=1):
                add(a, b, a, b)
            for _, start, stop in shifts:
                if start - timedelta(hours=2) <= a < stop:
                    add(a, b or stop, start, stop)
        return sorted(result)

    punches = {stamp(r["AttendanceDate"], r["AttendanceTime"]) for r in rows
               if r.get("AttendanceDate") and r.get("AttendanceTime") is not None}
    assigned = {day: {stamp(day, t) for t in info["cards"]}
                for day, info in calendar.get("shift_days", {}).items()}
    unused = punches.difference(*assigned.values())
    previous_end = None
    for day, start, stop in shifts:
        cards = assigned.get(day, set()).copy()
        # Keep early arrivals for parity, but never count before the shift.
        extra = {t for t in unused if start - timedelta(hours=2) <= t <= stop
                 and (previous_end is None or t > previous_end)}
        unused -= extra
        previous_end = stop
        times = sorted(cards | extra)
        for i in range(0, len(times), 2):
            add(times[i], times[i+1] if i+1 < len(times) else stop, start, stop)
    return result


async def authorized_windows(db, employee_id, now):
    employee = await db.get(Employee, employee_id)
    if not employee or not str(employee.personnel_code).isdigit():
        return []
    site = employee.site_id
    mapping = await db.scalar(select(AttendanceMapping).filter_by(site_id=site))
    conn = await db.scalar(select(SiteConnection).filter_by(site_id=site))
    if not mapping or not conn:
        return []
    paired = mapping.mapping_mode == AttendanceMappingMode.enter_exit_columns
    leave = await db.scalar(select(LeaveRequestMapping).filter_by(site_id=site))
    names = KaraNames(leave, mapping)
    calendar = conn.db_type == DbType.mssql and names.can_read_work_calendar
    if not paired and not calendar:
        return []
    first, last = day_key(now - timedelta(days=2)), day_key(now)
    code = int(employee.personnel_code)

    async def read():
        fetch = raw._fetch_raw_rows_enter_exit_sync if paired else raw._fetch_raw_rows_single_column_sync
        rows = await asyncio.to_thread(fetch, conn, mapping, code, first, last)
        overlay = await asyncio.to_thread(kara.fetch_overlay_sync, conn, names, code, first, last,
                                          calendar_only=True) if calendar else {}
        return rows, overlay

    rows, overlay = await raw._get_month_sources_cached(
        ("work", conn.id, mapping.id, code, first, last, calendar, paired), read)
    return windows(rows, overlay, paired, now)


def merge(parts):
    combined = []
    for a, b in sorted(parts):
        if b - a < timedelta(seconds=1):
            continue
        if combined and a <= combined[-1][1]:
            combined[-1] = combined[-1][0], max(b, combined[-1][1])
        else:
            combined.append((a, b))
    return combined


async def store(db, employee_id, intervals, allowed, now):
    # Reconcile recent clock-outs even if no new connected time is eligible.
    by_day = {(day, stop): [] for _, end, day, stop in allowed
              if now - timedelta(minutes=10) <= end < now}
    closed = set()
    for start, end, day, stop in allowed:
        for item in intervals:
            if not 1000 <= item.end_ms - item.start_ms <= 90000:
                continue
            a = max(start, datetime.fromtimestamp(item.start_ms / 1000, UTC), now - timedelta(days=1))
            b = min(end, datetime.fromtimestamp(item.end_ms / 1000, UTC), now)
            if (b - a).total_seconds() >= 1:
                if item.ended or (b == end and end < now):
                    closed.add(b)
                by_day.setdefault((day, stop), []).append((a, b))
    if not by_day:
        return 0
    await db.scalar(select(Employee.id).where(Employee.id == employee_id).with_for_update())
    count = 0
    for (day, stop), parts in by_day.items():
        existing = list(await db.scalars(select(PresenceSession).filter_by(
            employee_id=employee_id, kind="work_net", work_shift_day=day).order_by(PresenceSession.connected_at)))
        old = [(s.connected_at.replace(tzinfo=UTC) if not s.connected_at.tzinfo else s.connected_at,
                s.disconnected_at.replace(tzinfo=UTC) if not s.disconnected_at.tzinfo else s.disconnected_at)
               for s in existing]
        # A later upload can carry a corrected break/exit from the time clock.
        verified = [(max(a, start), min(b, end)) for a, b in old
                    for start, end, key, _ in allowed if key == day]
        combined = merge(verified + parts)
        # NULL last_seen_at denotes a confirmed end for network rows only.
        closed.update(b for (_, b), row in zip(old, existing) if row.last_seen_at is None)
        closed.update(end for _, end, key, _ in allowed if key == day and end < now)
        if combined == old and all((b in closed) == (row.last_seen_at is None)
                                   for (_, b), row in zip(old, existing)):
            continue
        for i, (a, b) in enumerate(combined):
            row = existing[i] if i < len(existing) else PresenceSession(
                employee_id=employee_id, kind="work_net", source="network", work_shift_day=day)
            row.connected_at, row.last_seen_at, row.disconnected_at = a, None if b in closed else b, b
            row.work_shift_end = stop
            row.duration_seconds = int((b-a).total_seconds())
            db.add(row)
        for row in existing[len(combined):]:
            await db.delete(row)
        count += len(parts)
    await db.commit()
    return count
