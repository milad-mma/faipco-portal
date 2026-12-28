"""Administrative edits share the ordinary transaction, receipt and conflict rules."""

from __future__ import annotations
import asyncio
from sqlalchemy import select
from app.models.leave_request import LeaveAdminChange
from app.services import leave_cancellation as lc, leave_guard as guard
from app.services import kara_attendance_writeback as w
from app.services import leave_request_service as s

EFFECTS = {"daily", "hourly", "forgotten"}


def inspect_effect(cur, n, rec):
    kind = rec.effect["kind"]
    if kind not in EFFECTS:
        return kind
    daily = kind == "daily"
    table = n.t("mor_mam") if daily else n.df_table
    pk = n.c("mor_mam", "ref_number") if daily else n.c("datafile", "id")
    cur.execute(
        f"SELECT {pk} AS K FROM {table} WITH (UPDLOCK,HOLDLOCK) WHERE {pk}=%(k)s", {"k": rec.effect["key"]}
    )
    matches = cur.fetchall()
    if not matches:
        return "missing"
    guard.require(len(matches) == 1)
    _, _, proof = guard.snapshot(cur, n, kind, rec.effect["key"])
    return "intact" if proof == rec.effect["stamp"] else "changed"


def validate(cur, n, c, row, cards):
    rid = row["RequestId"]
    point = row["CardNo"] in cards or w.is_exit_permit(row)
    rows = s._locked_request_rows(cur, c, n.leave, row["EmpNo"])
    if not point:
        s.assert_no_request_overlap(rows, row, cards, exclude_id=rid)
    elif row["CardNo"] in cards:
        guard.require(row.get("StartHour") is not None)
        if w.punch_exists(
            cur, n, row["EmpNo"], w._jalali_int(w._to_date(row["StartDate"])), row["StartHour"]
        ) or any(
            x["RequestId"] != rid
            and x.get("IsFinalApproved") != 0
            and x.get("AcceptCode") != 22
            and x["CardNo"] in cards
            and x["StartDate"] == row["StartDate"]
            and x["StartHour"] == row["StartHour"]
            for x in rows
        ):
            raise s.RequestConflictError("برای این زمان قبلاً تردد یا درخواست ثبت شده است.")
    s._check_attendance_conflicts(cur, n, dict(row, _point=True) if point else row)


def update(cur, n, c, rid, changes):
    if not changes:
        return
    q = lambda k: s._quote(c.db_type, k)
    branch, params = s._branch_filter_sql(q, n.leave)
    sets = ", ".join(f"{q(k)}=%({i})s" for i, k in enumerate(changes))
    cur.execute(
        f"UPDATE {n.requests_table} SET {sets} OUTPUT INSERTED.{n.requests_id} AS Rid "
        f"WHERE {n.requests_id}=%(r)s {branch}",
        {**params, "r": rid, **{str(i): v for i, v in enumerate(changes.values())}},
    )
    guard.require(cur.fetchall() == [{"Rid": rid}])


def edit(cur, n, c, rec, expected, changes, cards, actor, note, resolve):
    m = n.leave
    rid = rec.request_id
    original = lc.check(cur, n, c, rec)
    guard.require(original == expected and rec.effect["kind"] not in ("deleted", "cancelled", "closed"))
    changes = dict(changes)
    previous = original["IsFinalApproved"]
    status = changes.get(m.is_final_approved_column, previous)
    state = inspect_effect(cur, n, rec)
    rebuild = bool(set(changes) - {m.description_column, m.is_final_approved_column}) or status != previous
    if resolve:
        if state not in ("missing", "changed", "unowned") or previous != 1 or changes:
            raise s.RequestConflictError(
                "فقط مغایرت تأییدشدهٔ کارکرد را می‌توان بست. درخواست سالم باید از گردش ابطال عبور کند."
            )
        status = False
        changes[m.is_final_approved_column] = False
        rebuild = True
    if status != previous:
        if actor is None or actor == original["EmpNo"]:
            raise s.RequestConflictError("برای تغییر وضعیت، حساب مدیر باید به پرسنل مجاز دیگری متصل باشد.")
        changes[m.approval_by_manager_column] = actor if status is not None else None
        changes[m.approval_date_column] = w.kara_now() if status is not None else None
    if rebuild and previous and not resolve:
        if state in ("missing", "changed", "unowned"):
            raise s.RequestConflictError("کارکرد با رسید مطابقت ندارد. ابتدا مغایرت را بررسی کنید.")
        if original["CardNo"] in cards and status == 1:
            raise s.RequestConflictError("برای تغییر ساعت تردد تأییدشده ابتدا درخواست ابطال ثبت کنید.")
        guard.reverse(
            cur, n, original, actor or original.get("ApprovalByManagerEmpNo"), m.application_id_value, rec.effect
        )
    if rebuild:
        if m.duration_column in changes and n.has("wf_requests", "requested_time"):
            changes[n.raw("wf_requests", "requested_time")] = str(changes[m.duration_column])
        if m.start_date_column in changes:
            changes[m.persian_start_date_column] = w._jalali_int(w._to_date(changes[m.start_date_column]))
        if status != 1:
            changes[n.raw("wf_requests", "accept_code")] = None
    update(cur, n, c, rid, changes)
    current = lc.read(cur, c, m, rid)
    guard.require(current["EmpNo"] == original["EmpNo"] and current["IsFinalApproved"] == status)
    effect = dict(rec.effect)
    if rebuild:
        if status != 0:
            validate(cur, n, c, current, cards)
        if status == 1:
            if current["CardNo"] in cards:
                raise s.RequestConflictError("تأیید تردد فراموش‌شده باید از کارتابل انجام شود.")
            current["_restored"] = original.get("_restored")
            code = w.apply_on_approval(
                cur,
                n,
                current,
                actor or current["ApprovalByManagerEmpNo"],
                m.application_id_value,
                current.get("_Branch") or s._effective_branch(m) or 1,
            )
            guard.require(code in (0, 8))
            effect = current.get("_effect") or {
                "kind": "waiting" if code == 8 else "exit",
                "direct": bool(current.get("_direct")),
            }
            guard.require(effect["kind"] != "exit" or w.is_exit_permit(current))
            if previous and state == "intact" and code == 8:
                raise s.RequestConflictError("برای بازهٔ جدید تردد معتبری پیدا نشد. اثر قبلی حفظ شد.")
            guard.require(lc.read(cur, c, m, rid).get("AcceptCode") == code)
        else:
            effect = {"kind": "closed" if resolve else ("rejected" if status == 0 else "new")}
    if original.get("_restored"):
        effect["restored"] = original["_restored"]
    if rec.effect.get("legacy"):
        effect["legacy"] = True
    if note is not None:
        if not actor or not m.wf_reviews_table_name or m.wf_reviews_approved_type_value is None:
            raise s.RequestConflictError("برای ثبت نظر، اتصال مدیر به پرسنل و نگاشت نظرات لازم است.")
        s._insert_review_sync(c, m, rid, actor, note, m.wf_reviews_approved_type_value, cursor=cur)
    final = lc.read(cur, c, m, rid)
    return final, dict(effect, wf=lc.wf_stamp(cur, n, rid)), state


async def apply(service, site, c, m, row, changes, cards, user, reason, note, resolve, expected):
    db = service.db
    if not user or not reason.strip():
        raise s.LeaveRequestError("دلیل تغییر را وارد کنید.")
    if not expected or expected != lc.stamp(row):
        raise s.LeaveRequestError("درخواست تغییر کرده است. فهرست را تازه کنید.")
    rec = await lc.locked(service, site, row["RequestId"], c, m, row, admin=True)
    owner = await s.unique_source_employee(db, site, row["EmpNo"])
    if not owner or owner.id != rec.employee_id or owner.site_id != site:
        raise s.LeaveRequestError("مالکیت درخواست در سایت تأیید نشد.")
    actor = None
    if user.employee_id:
        emp = await db.get(s.Employee, user.employee_id)
        if emp and emp.is_active and emp.is_enabled and emp.site_id in await service._same_source_site_ids(site):
            code = s._to_personnel_code_int(emp)
            if await s.unique_source_employee(db, site, code) == emp:
                actor = code
    if changes and row["IsFinalApproved"] and actor == row["EmpNo"]:
        raise s.LeaveRequestError("ویرایش مدیریتی درخواست تأییدشدهٔ خودتان مجاز نیست.")
    if rec.effect["kind"] == "forwarded" and changes:
        raise s.LeaveRequestError("درخواست ارجاع‌شده را از کارتابل منابع انسانی بررسی کنید.")
    if (
        not resolve
        and row["IsFinalApproved"]
        and changes
        and actor is None
        and set(changes) != {m.description_column}
    ):
        raise s.LeaveRequestError("برای اصلاح کارکرد، حساب مدیر باید به پرسنل مجاز متصل باشد.")
    n = await service._get_kara_names(site, m, c)
    audit = LeaveAdminChange(
        site_id=site,
        request_id=rec.request_id,
        user_id=user.id,
        action="resolve" if resolve else "edit",
        reason=reason.strip(),
        details={},
    )
    db.add(audit)
    await db.flush()
    try:
        final, effect, state = await asyncio.to_thread(
            s._run_kara_writeback_sync, c, n, edit, c, rec, row, changes, cards, actor, note, resolve
        )
    except s.RequestConflictError as exc:
        raise s.LeaveRequestError(str(exc)) from exc
    except Exception as exc:
        raise s.LeaveRequestError("نتیجه تغییر در کاراوب تأیید نشد. پیش از تکرار، وضعیت را بررسی کنید.") from exc
    audit.details = {
        "before": rec.stamp,
        "after": lc.stamp(final),
        "fields": list(changes),
        "note_added": note is not None,
        "previous": rec.effect["kind"],
        "effect": effect["kind"],
        "inspection": state,
    }
    rec.stamp, rec.effect = lc.stamp(final), effect
    if final["IsFinalApproved"] != row["IsFinalApproved"] and final["IsFinalApproved"] is not None:
        await lc.queue_decision(
            service, rec, final, final["IsFinalApproved"], final["CardNo"] in cards, note or reason
        )
    await lc.persist(db)


async def inspect_request(service, site, rid):
    m, c = await service._get_mapping_and_connection(site)
    n = await service._get_kara_names(site, m, c)
    if n is None:
        raise s.LeaveRequestError("بررسی کارکرد فقط برای کاراوب فعال است.")
    rows = await asyncio.to_thread(
        s._select_requests_sync, c, m, f"{s._quote(c.db_type,m.request_id_column)}=%(r)s", {"r": rid}
    )
    if len(rows) != 1:
        raise s.LeaveRequestError("درخواست پیدا نشد.")
    row = rows[0]
    await service._ensure_request_in_site(site, row, False)
    rec = await service.db.get(lc.Receipt, (site, rid))
    state = "unverified"
    if rec and rec.source == lc.source(c, m) and rec.stamp == lc.stamp(row):

        def read(cur, n):
            lc.check(cur, n, c, rec)
            return inspect_effect(cur, n, rec)

        if rec.effect["kind"] in ("closed", "cancelled"):
            state = rec.effect["kind"]
        elif rec.reviewer_id:
            state = "pending"
        else:
            try:
                state = await asyncio.to_thread(s._run_kara_writeback_sync, c, n, read)
            except s.RequestConflictError:
                state = "unverified"
    elif not rec and lc.legacy_kind(row) == "unowned":
        state = "unowned"
    notes = await service.db.scalars(
        select(LeaveAdminChange)
        .where(LeaveAdminChange.site_id == site, LeaveAdminChange.request_id == rid)
        .order_by(LeaveAdminChange.id.desc())
        .limit(20)
    )
    return {
        "state": state,
        "stamp": lc.stamp(row),
        "events": [dict(action=a.action, reason=a.reason, at=a.created_at) for a in notes],
    }
