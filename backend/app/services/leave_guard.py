"""SQL Server receipt checks. All reads and writes use the caller's transaction."""

import hashlib
import json
from datetime import timedelta

from app.services.kara_request_conflicts import RequestConflictError


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def require(condition):
    if not condition:
        raise RequestConflictError("مالکیت یا وضعیت رکورد کاراوب تأیید نشد. بررسی منابع انسانی لازم است.")


def snapshot(cur, n, kind, key):
    daily = kind == "daily"
    group = "mor_mam" if daily else "datafile"
    table = n.t(group) if daily else n.df_table
    pk = n.c(group, "ref_number" if daily else "id")
    cur.execute(f"SELECT * FROM {table} WITH (UPDLOCK,HOLDLOCK) WHERE {pk}=%(k)s", {"k": key})
    rows = cur.fetchall()
    require(len(rows) == 1)
    row = rows[0]
    # Reject mappings that would validate a different key from the written key.
    require(row["RefNumber" if daily else "Id"] == key)
    if daily:
        cur.execute(
            f"SELECT * FROM {n.t('log_mor_mam')} WITH (UPDLOCK,HOLDLOCK) "
            f"WHERE {n.c('log_mor_mam','ref_number')}=%(k)s",
            {"k": key},
        )
    else:
        L = lambda r: n.c("log_datafile", r)
        cur.execute(
            f"SELECT * FROM {n.t('log_datafile')} WITH (UPDLOCK,HOLDLOCK) "
            f"WHERE {L('emp_no')}=%(e)s AND {L('io_date')}=%(d)s "
            f"AND ({L('old_time')}=%(t)s OR {L('new_time')}=%(t)s)",
            {"e": row["Emp_No"], "d": row["Date"], "t": row["Time"]},
        )
    trail = sorted(map(digest, cur.fetchall()))
    return row, trail, digest([table, pk, row, trail])


def device(row, trail, emp, day, minute, branch, *, trusted_reader=False):
    return (
        not trail
        and row["Emp_No"] == emp
        and row["Date"] == day
        and row["Time"] == minute
        and row["Modify"] == 0
        and (row["DeviceNumber"] or 0) > 0
        and (row["ApplicationId"] == 32 or (trusted_reader and row["ApplicationId"] == 1))
        and row["Status"] == row["Duration"] == 0
        and row["BranchCode"] == branch
    )


def record(cur, n, request, kind, key, **extra):
    row, trail, stamp = snapshot(cur, n, kind, key)
    require(row["Emp_No"] == request["EmpNo"] and len(trail) == extra.get("prior_logs", 0) + 1)
    if kind == "hourly":
        require(row["Status"] == request["CardNo"] and row["Duration"] == extra["duration"])
    request["_effect"] = dict(
        kind=kind,
        key=int(key),
        stamp=stamp,
        effect_table=n.t("mor_mam") if kind == "daily" else n.df_table,
        **extra,
    )


def reverse(cur, n, request, actor, app_id, effect):
    from app.services import kara_attendance_writeback as w

    kind = effect["kind"]
    if kind in ("waiting", "exit", "forwarded"):
        require(
            (kind == "waiting" and request.get("AcceptCode") == 8)
            or (kind == "exit" and w.is_exit_permit(request) and request.get("AcceptCode") == 0)
            or (kind == "forwarded" and request.get("IsFinalApproved") is None)
        )
        return
    require(kind in ("daily", "hourly", "forgotten") and request.get("AcceptCode") == 0)
    key = effect["key"]
    row, _, stamp = snapshot(cur, n, kind, key)
    emp = request["EmpNo"]
    require(stamp == effect["stamp"] and row["Emp_No"] == emp)
    uid, username = w._log_user(cur, n, emp, [actor])
    _, today, now = w._now_parts()
    if kind == "hourly":
        day = w._to_date(request["StartDate"]) + timedelta(days=effect["offset"])
        require(w._jalali_int(day) == row["Date"])
        w._update_punch(
            cur,
            n,
            row,
            emp,
            day,
            0,
            0,
            uid,
            username,
            app_id,
            today,
            now,
            restore=True,
            checksum=effect["checksum"],
        )
        restored, trail, restored_stamp = snapshot(cur, n, kind, key)
        require(digest(restored) == effect["original"] and len(trail) == effect.get("prior_logs", 0) + 2)
        request["_restored"] = restored_stamp
        w._set_io_time(cur, n, request["RequestId"], None, None)
        return
    daily = kind == "daily"
    table = n.t("mor_mam") if daily else n.df_table
    pk = n.c("mor_mam", "ref_number") if daily else n.c("datafile", "id")
    cur.execute(f"DELETE FROM {table} OUTPUT DELETED.{pk} AS Removed WHERE {pk}=%(k)s", {"k": key})
    require(cur.fetchall() == [{"Removed": key}])
    if daily:
        fields = "Emp_No S_Date S_DateStandard E_Date E_DateStandard Requested StandardRequested Issue_Date Type Babat Inc_Type BranchCode"
        log = dict(zip("e sd sds ed eds rq sr is ty bb it b".split(), (row[f] for f in fields.split())))
        w._log_mor_mam(cur, n, dict(log, u=uid), key, 3, username, app_id)
    else:
        w._log_punch_change(
            cur,
            n,
            uid,
            username,
            (app_id << w._EDITOR_SHIFT) | (row["ApplicationId"] & 65535),
            today,
            now,
            row["Date"],
            emp,
            row["BranchCode"],
            old=row,
            new=None,
        )
