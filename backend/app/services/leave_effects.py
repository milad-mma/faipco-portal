"""Read-only coverage. A matching card is never proof of portal ownership."""

import asyncio
from collections import defaultdict
from datetime import timedelta
from app.services import kara_attendance_writeback as w


def covered(row, punches, ref):
    """Use the same entry/exit gaps as the attendance report, clipped by explicit duration."""
    start = w._hhmm_to_minutes(row["StartHour"])
    end = w._hhmm_to_minutes(row["EndHour"])
    if end < start:
        end += 1440
    bounds = ref if isinstance(ref, tuple) else None
    if bounds and row.get("OperationsID") != w.MISSION_OPERATION_ID:
        start, end = max(start, bounds[0]), min(end, bounds[1])
    if start >= end or (ref == "off" and row.get("OperationsID") != w.MISSION_OPERATION_ID):
        return False
    lo, hi = (bounds[0] - 180, bounds[1] + 360) if bounds else (0, max(1439, end))
    ordered = sorted(((t, r) for t, r in punches if lo <= t <= hi), key=lambda p: p[0])
    if len(set(t for t, _ in ordered)) != len(ordered):
        return False
    for i, (t, p) in enumerate(ordered):
        if not p.get("Status") or p["Status"] != row["CardNo"]:
            continue
        duration = int(p.get("Duration") or 0)
        if duration < 0 or duration % 100 >= 60:
            continue
        minutes = w._hhmm_to_minutes(duration)
        if i % 2:
            a = t
            b = ordered[i + 1][0] if i + 1 < len(ordered) else (bounds[1] if bounds else t + minutes)
            if minutes:
                b = min(b, t + minutes)
        else:
            a = ordered[i - 1][0] if i else (bounds[0] if bounds else t - minutes)
            b = t
            if minutes:
                a = max(a, t - minutes)
        if a <= start and end <= b:
            return True
    return False


def direct_match(row, punches, ref):
    """Match one independently marked gap, never a merely nearby clock time."""
    if not isinstance(ref, tuple) or row.get("CardNo") not in (9, 17):
        return None
    start, end = map(w._hhmm_to_minutes, (row["StartHour"], row["EndHour"]))
    if end < start:
        end += 1440
    start, end = max(start, ref[0]), min(end, ref[1])
    if start >= end:
        return None
    ordered = sorted(((t, p) for t, p in punches if ref[0] - 180 <= t <= ref[1] + 360), key=lambda x: x[0])
    if len(set(t for t, p in ordered)) != len(ordered):
        return None
    found = []
    for i, (t, p) in enumerate(ordered):
        if not p.get("Status"):
            continue
        a, b = (
            (t, ordered[i + 1][0] if i + 1 < len(ordered) else ref[1])
            if i % 2
            else (ordered[i - 1][0] if i else ref[0], t)
        )
        if max(a, start) >= min(b, end):
            continue
        if not (
            p["Status"] == row["CardNo"]
            and p.get("ApplicationId") == 32
            and p.get("Edited") == 0
            and p.get("Duration") == 0
            and (p.get("DeviceNumber") or 0) > 0
            and p.get("BranchCode") == row.get("_Branch", 1)
            and p.get("HasLog") == 0
        ):
            return None
        found.append(p)
    return found[0] if len(found) == 1 else None


def provenance(n, locked=False):
    D = lambda k: n.c("datafile", k)
    L = lambda k: n.c("log_datafile", k)
    lock = " WITH (UPDLOCK,HOLDLOCK)" if locked else ""
    if not n.has("log_datafile") or not all(
        n.has("datafile", k) for k in ("application_id", "device_number", "modify")
    ):
        return "1 AS HasLog,"
    return (
        f"d.{D('application_id')} AS ApplicationId,d.{D('device_number')} AS DeviceNumber,d.{D('modify')} AS Edited,"
        f"CASE WHEN d.{D('status')}<>0 AND EXISTS (SELECT 1 FROM {n.t('log_datafile')} AS l{lock} "
        f"WHERE l.{L('emp_no')}=d.{n.df_emp_no} AND l.{L('io_date')}=d.{n.df_date} "
        f"AND (l.{L('old_time')}=d.{n.df_time} OR l.{L('new_time')}=d.{n.df_time})) THEN 1 ELSE 0 END AS HasLog,"
    )


def observe(cur, n, rows):
    groups = defaultdict(list)
    for row in rows:
        day = w._to_date(row["StartDate"])
        groups[(row["EmpNo"], day)].append(row)
    keys = list(
        dict.fromkeys((emp, w._jalali_int(day + timedelta(days=k))) for emp, day in groups for k in (-1, 0, 1))
    )
    data = defaultdict(list)
    for offset in range(0, len(keys), 200):
        params = {}
        conditions = []
        for i, (emp, j) in enumerate(keys[offset : offset + 200]):
            params.update({f"e{i}": emp, f"d{i}": j})
            conditions.append(f"({n.df_emp_no}=%(e{i})s AND {n.df_date}=%(d{i})s)")
        cur.execute(
            f"SELECT {provenance(n)} {n.df_emp_no} AS EmpNo,{n.df_date} AS JDay,{n.df_time} AS PunchTime,"
            f"{n.c('datafile','status')} AS Status,{n.c('datafile','duration')} AS Duration,"
            f"{n.c('datafile','branch_code')} AS BranchCode FROM {n.df_table} AS d WHERE "
            + " OR ".join(conditions),
            params,
        )
        for p in cur.fetchall():
            data[p["EmpNo"], p["JDay"]].append(p)
    for (emp, day), requests in groups.items():
        punches = [
            (1440 * k + w._hhmm_to_minutes(p["PunchTime"]), p)
            for k in (-1, 0, 1)
            for p in data[emp, w._jalali_int(day + timedelta(days=k))]
        ]
        for row in requests:
            if not any(p["Status"] == row["CardNo"] for _, p in punches):
                row["_coverage"] = "waiting"
                continue
            start, end = map(w._hhmm_to_minutes, (row["StartHour"], row["EndHour"]))
            ref = w._shift_ref(cur, n, emp, day, start, end + (1440 if end < start else 0))
            scoped = [(t, p) for t, p in punches if p["BranchCode"] == row.get("_Branch", 1)]
            matched = direct_match(row, scoped, ref)
            # Only use full interval matching for older feeds or a previously logged workflow mark.
            compatible = not any(
                p.get("Status") == row["CardNo"]
                and "ApplicationId" in p
                and (p["ApplicationId"] in (1, 32, 65568) or p.get("Edited"))
                for _, p in scoped
            )
            row["_coverage"] = (
                "external" if matched or (compatible and covered(row, scoped, ref)) else "unverified"
            )


async def enrich(service, site, c, m, rows):
    from app.services import leave_request_service as s

    candidates = [
        r
        for r in rows
        if r.get("IsFinalApproved") == 1
        and r.get("AcceptCode") == 8
        and r.get("StartHour") is not None
        and r.get("EndHour") is not None
        and r.get("StartDate")
        and not w.is_exit_permit(r)
        and "_cancel" not in r
    ]
    if not candidates or c.db_type != s.DbType.mssql:
        return
    for r in candidates:
        r["_coverage"] = "unverified"
    try:
        n = await service._get_kara_names(site, m, c)
        if n and n.can_read_hourly_marks:
            await asyncio.to_thread(s._run_kara_writeback_sync, c, n, observe, candidates)
    except Exception:
        s.logger.warning("بررسی کارکرد درخواست‌های ساعتی کامل نشد", exc_info=True)
