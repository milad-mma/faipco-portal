"""Intersect observed Android connectivity with real time-clock punches in Tehran."""
import asyncio
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import jdatetime
from sqlalchemy import select, or_, and_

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


OPEN_GRACE = timedelta(hours=6)
MAX_SPAN = timedelta(days=1)


class AttendanceWindows(list):
    """Keep the original (start, observed_end, shift_day, official_end) API."""

    def __init__(self):
        super().__init__()
        # Actual exit or safety limit, distinct from both now and official_end.
        self.until = {}


def windows(rows, calendar, paired, now):
    """Intersect punches with shift ownership. No device time is inferred here."""
    shifts = []
    for day, (a, b) in sorted(calendar.get("shift_times", {}).items()):
        start, stop = stamp(day, a), stamp(day, b)
        if stop < start:
            stop += timedelta(days=1)
        if start < stop <= start + MAX_SPAN:
            shifts.append((day, start, stop))
    result = AttendanceWindows()

    def add(a, b, start, stop, boundary):
        # A recorded exit can validate longer overtime than an open punch.
        limit = min(boundary, b if b is not None else stop + OPEN_GRACE)
        left, right = max(a, start), min(limit, now)
        if left < right:
            key = start.astimezone(TZ).date()
            result.append((left, right, key, stop))
            result.until[key] = max(limit, result.until.get(key, limit))

    pairs = {}
    if paired:
        for r in rows:
            if r.get("EnterDate") is None or r.get("EnterTime") is None:
                continue
            a = stamp(r["EnterDate"], r["EnterTime"])
            if (r.get("ExitDate") is None) != (r.get("ExitTime") is None):
                continue
            b = stamp(r["ExitDate"], r["ExitTime"]) if r.get("ExitDate") is not None else None
            if b is not None and not a < b <= a + MAX_SPAN:
                continue
            if a not in pairs or (b is not None and (pairs[a] is None or b < pairs[a])):
                pairs[a] = b
        if not any(start <= now for _, start, _ in shifts):
            for a, b in sorted(pairs.items()):
                if b is not None:
                    add(a, b, a, b, b)
            return result
    else:
        punches = {stamp(r["AttendanceDate"], r["AttendanceTime"]) for r in rows
                   if r.get("AttendanceDate") and r.get("AttendanceTime") is not None}
        assigned = {day: {stamp(day, t) for t in info["cards"]}
                    for day, info in calendar.get("shift_days", {}).items()}
        unused = punches.difference(*assigned.values())

    early = timedelta(hours=2)
    claimed = set()
    for index, (day, start, stop) in enumerate(shifts):
        boundary = start + MAX_SPAN
        if index + 1 < len(shifts):
            boundary = min(boundary, shifts[index + 1][1])
        # Ambiguous unassigned punches near the next shift belong to that shift.
        raw_end = min(boundary, max(stop, boundary - early)) if index + 1 < len(shifts) else boundary
        if paired:
            entries = sorted(a for a in pairs if a not in claimed and start - early <= a < raw_end)
            claimed.update(entries)
            for i, a in enumerate(entries):
                end = boundary if i + 1 == len(entries) else entries[i+1]
                add(a, pairs[a], start, stop, end)
            continue

        cards = assigned.get(day, set())
        extra = {t for t in unused if start - early <= t < raw_end or t == stop <= boundary}
        # A late unassigned clock-out can fall in the next early-arrival
        # band. Close a still-open pair first. Explicitly assigned cards
        # of the next day were already removed from unused.
        regular = cards | extra
        if len(regular) % 2 and max(regular) < raw_end and raw_end < boundary:
            late = min((t for t in unused if raw_end <= t < boundary), default=None)
            if late is not None and late <= stop + OPEN_GRACE:
                extra.add(late)
        unused -= extra
        times = sorted(cards | extra)
        # A lone unassigned after-hours card could be an exit with a
        # missing entry. Only trust explicit assignment or a prior pair.
        if len(times) == 1 and times[0] >= stop and not cards:
            continue
        for i in range(0, len(times), 2):
            add(times[i], times[i+1] if i+1 < len(times) else None, start, stop, boundary)
    return result


def has_open_window(allowed, now):
    limits = getattr(allowed, "until", {})
    return any(b == now and limits.get(day, stop) > now for _, b, day, stop in allowed)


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
        overlay = await asyncio.to_thread(kara.fetch_overlay_sync, conn, names, code, first, day_key(now + MAX_SPAN),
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
    # Reconcile even delayed exits and breaks, including when Android has
    # already clipped the whole batch. Never purge history on missing sources.
    limits = getattr(allowed, "until", {})
    by_day = {}
    for _, end, day, stop in allowed:
        if end < now or limits.get(day, stop) <= now:
            by_day.setdefault(day, [])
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
                by_day.setdefault(day, []).append((a, b))
    if not by_day:
        return 0
    # Do not rewrite or lock unchanged days on each poll after clock-out.
    p = PresenceSession
    review = []
    for day, parts in by_day.items():
        if parts:
            continue
        spans = [(a, b) for a, b, d, _ in allowed if d == day]
        review.append(and_(p.work_shift_day == day, or_(
            p.last_seen_at.is_not(None),
            ~or_(*(and_(p.connected_at >= a, p.disconnected_at <= b) for a, b in spans)),
        )))
    if review:
        changed = set(await db.scalars(select(p.work_shift_day).where(
            p.employee_id == employee_id, p.kind == "work_net", or_(*review)).distinct()))
        by_day = {d: parts for d, parts in by_day.items() if parts or d in changed}
        if not by_day:
            return 0
    await db.scalar(select(Employee.id).where(Employee.id == employee_id).with_for_update())
    count = 0
    for day, parts in by_day.items():
        stop = max(s for _, _, key, s in allowed if key == day)
        until = limits.get(day, stop)
        existing = list(await db.scalars(select(PresenceSession).filter_by(
            employee_id=employee_id, kind="work_net", work_shift_day=day).order_by(PresenceSession.connected_at)))
        old = [(s.connected_at.replace(tzinfo=UTC) if not s.connected_at.tzinfo else s.connected_at,
                s.disconnected_at.replace(tzinfo=UTC) if not s.disconnected_at.tzinfo else s.disconnected_at)
               for s in existing]
        if old and old[-1][1] > now:
            # An earlier request completed out of order. Never truncate newer evidence.
            continue
        # A later upload can carry a corrected break/exit from the time clock.
        verified = [(max(a, start), min(b, end)) for a, b in old
                    for start, end, key, _ in allowed if key == day]
        combined = merge(verified + parts)
        # NULL last_seen_at denotes a confirmed end for network rows only.
        closed.update(b for (_, b), row in zip(old, existing) if row.last_seen_at is None)
        closed.update(end for _, end, key, _ in allowed if key == day and end < now)
        open_starts = [a for a, end, key, _ in allowed if key == day and end == now and until > now]
        closed.update(b for _, b in combined if not open_starts or b <= max(open_starts))
        if combined == old and all(
            (b in closed) == (row.last_seen_at is None)
            and row.work_shift_end is not None and row.work_shift_end.replace(tzinfo=UTC) == stop
            and row.work_presence_until is not None and row.work_presence_until.replace(tzinfo=UTC) == until
            for (_, b), row in zip(old, existing)
        ):
            continue
        for i, (a, b) in enumerate(combined):
            row = existing[i] if i < len(existing) else PresenceSession(
                employee_id=employee_id, kind="work_net", source="network", work_shift_day=day)
            row.connected_at, row.last_seen_at, row.disconnected_at = a, None if b in closed else b, b
            row.work_shift_end = stop
            row.work_presence_until = until
            row.duration_seconds = int((b-a).total_seconds())
            db.add(row)
        for row in existing[len(combined):]:
            await db.delete(row)
        count += len(parts)
    await db.commit()
    return count
