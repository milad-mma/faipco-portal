"""One-way operations inside a locked KaraWeb transaction. Never delete dependent records."""

import asyncio
from sqlalchemy import select
from app.services import leave_admin as admin, leave_cancellation as lc, leave_guard as guard
from app.services import leave_request_service as s
from app.models.leave_request import LeaveAdminChange
from app.services.leave_guard import require

R = lc.Receipt


def allowed(rec):
    return bool(
        rec
        and rec.request_id > 0
        and not rec.reviewer_id
        and not rec.effect.get("legacy")
        and rec.effect["kind"] in admin.EFFECTS | {"new", "waiting", "rejected", "exit", "forwarded", "closed"}
    )


def admin_allowed(rec):
    return bool(rec and rec.request_id > 0 and rec.effect["kind"] not in ("external", "deleted"))


async def admin_receipt(service, site, c, m, n, row):
    db = service.db
    rid = row["RequestId"]
    require(rid > 0)
    rec = await db.scalar(
        select(R)
        .where(R.site_id == site, R.request_id == rid)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not rec and lc.legacy_kind(row):
        rec = await lc.legacy(service, site, c, m, row)
    if not rec:
        # Without evidence of submission, only archive the exact portal listing.
        owner = await s.unique_source_employee(db, site, row["EmpNo"])
        require(owner and owner.site_id == site)
        rec = R(
            site_id=site,
            request_id=rid,
            employee_id=owner.id,
            source=lc.source(c, m),
            stamp=lc.stamp(row),
            effect={"kind": "listing", "legacy": True},
            history=[],
        )
        db.add(rec)
        await db.flush()
    require(rec.stamp == lc.stamp(row) and rec.source == lc.source(c, m))
    return rec


def dependent(cur, n, c, rid):
    m = n.leave
    q = lambda k: s._quote(c.db_type, k)
    for table, col in [
        (m.wf_reviews_table_name, m.wf_reviews_request_id_column),
        (m.wf_moveup_table_name, n.raw("wf_moveup", "request_id")),
        (m.wf_attachment_table_name, n.raw("wf_attachment", "request_id")),
        (m.wf_parallel_approval_table_name, n.raw("wf_parallel", "request_id")),
    ]:
        if not table:
            continue
        cur.execute(
            f"SELECT TOP 1 1 AS X FROM {q(table)} WITH (UPDLOCK,HOLDLOCK) WHERE {q(col)}=%(r)s", {"r": rid}
        )
        if cur.fetchone():
            return True
    return False


def cleared(cur, n, rec, row):
    from datetime import timedelta

    w = s.kara_wb
    e = rec.effect
    if e["kind"] != "hourly":
        return False
    current, _, _ = guard.snapshot(cur, n, "hourly", e["key"])
    if current["Status"] != 0 or current["Duration"] != 0 or current["Emp_No"] != row["EmpNo"]:
        return False
    if current["Date"] != w._jalali_int(w._to_date(row["StartDate"]) + timedelta(days=e["offset"])):
        return False
    # Compare against the original raw device row, excluding only editor bits and checksum.
    raw = dict(current, Checksum=e["checksum"], ApplicationId=current["ApplicationId"] & 65535)
    return guard.digest(raw) == e["original"]


def remove(cur, n, c, rec, owner_code, actor=None):
    require(allowed(rec) if actor is None else admin_allowed(rec))
    m = n.leave
    if rec.effect["kind"] in ("cancelled", "listing"):
        require(actor is not None)
        lc.wf_stamp(cur, n, rec.request_id)
        row = lc.read(cur, c, m, rec.request_id)
        require(lc.stamp(row) == rec.stamp and row["EmpNo"] == owner_code)
        return rec.stamp, "listing", None, True
    row = lc.check(cur, n, c, rec)
    require(row["EmpNo"] == owner_code)
    if rec.effect["kind"] in admin.EFFECTS:
        daily = rec.effect["kind"] == "daily"
        table = n.t("mor_mam") if daily else n.df_table
        require(table == rec.effect.get("effect_table", table if daily else "[DataFile]"))
    state = admin.inspect_effect(cur, n, rec)
    restored = None
    if actor is None:
        require(rec.effect["kind"] in admin.EFFECTS and row["IsFinalApproved"] == 1 and row.get("AcceptCode") == 0)
        if state != "missing" and not (state == "changed" and cleared(cur, n, rec, row)):
            return None
    elif state == "intact":
        if not actor or actor == owner_code:
            raise s.LeaveRequestError("برای برگشت کارکرد، حساب مدیر باید به پرسنل مجاز دیگری متصل باشد.")
        guard.reverse(cur, n, row, actor, m.application_id_value, rec.effect)
        restored = row.get("_restored")
    rid = rec.request_id
    if rec.effect.get("legacy") or dependent(cur, n, c, rid):
        # Keep the parent of existing reviews/attachments intact, but release the interval.
        admin.update(
            cur, n, c, rid, {m.is_final_approved_column: False, n.raw("wf_requests", "accept_code"): None}
        )
        final = lc.read(cur, c, m, rid)
        require(final["IsFinalApproved"] == 0 and final["EmpNo"] == owner_code)
        return lc.stamp(final), state, restored, True
    q = lambda k: s._quote(c.db_type, k)
    branch, params = s._branch_filter_sql(q, m)
    cur.execute(
        f"DELETE FROM {n.requests_table} OUTPUT DELETED.{n.requests_id} AS Rid WHERE {n.requests_id}=%(r)s "
        f"AND {q(m.emp_no_column)}=%(e)s {branch}",
        dict(params, r=rid, e=owner_code),
    )
    require(cur.fetchall() == [{"Rid": rid}])
    return rec.stamp, state, restored, False


async def apply(service, c, n, rec, user=None):
    db = service.db
    require((admin_allowed(rec) if user else allowed(rec)) and rec.source == lc.source(c, n.leave))
    owner = await db.get(s.Employee, rec.employee_id)
    require(owner and owner.site_id == rec.site_id)
    code = s._to_personnel_code_int(owner)
    require(await s.unique_source_employee(db, rec.site_id, code) == owner)
    actor = None
    if user:
        person = await db.get(s.Employee, user.employee_id) if user.employee_id else None
        actor = 0
        if (
            person
            and person.is_active
            and person.is_enabled
            and person.site_id in await service._same_source_site_ids(rec.site_id)
        ):
            actor = s._to_personnel_code_int(person)
            require(await s.unique_source_employee(db, rec.site_id, actor) == person)
        if rec.reviewer_id:
            require(actor and actor != code)
            rec.reviewer_id = None
            rec.history = [
                *rec.history,
                dict(
                    stage="rejected",
                    actor=person.id,
                    note="حذف مدیریتی درخواست اصلی",
                    at=s.kara_wb.kara_now().isoformat(),
                ),
            ]
            await lc.messages(service, rec, owner, n.leave, c, "rejected", None, rec.history[-1]["note"])
        db.add(
            LeaveAdminChange(
                site_id=rec.site_id,
                request_id=rec.request_id,
                user_id=user.id,
                action="delete",
                reason="حذف مدیریتی",
                details={"before": rec.stamp},
            )
        )
        await db.flush()
    result = await asyncio.to_thread(s._run_kara_writeback_sync, c, n, remove, c, rec, code, actor)
    if result:
        stamp, state, restored, archived = result
        rec.effect = dict(
            rec.effect,
            kind="deleted",
            previous=rec.effect["kind"],
            restored=restored,
            removal=state,
            archived=archived,
            automatic=user is None,
            removed_at=s.kara_wb.kara_now().isoformat(),
        )
        rec.stamp = stamp
        await lc.persist(db)
        return True
    return False


async def visible(service, sites, rows):
    if not rows:
        return rows
    hidden = set(
        await service.db.scalars(
            select(R.stamp).where(
                R.site_id.in_(sites),
                R.effect["kind"].as_string() == "deleted",
                R.effect["archived"].as_boolean().is_(True),
            )
        )
    )
    return [row for row in rows if lc.stamp(row) not in hidden] if hidden else rows


def candidates(cur, n, entries):
    pending = []
    for kind in admin.EFFECTS:
        keys = {int(key): rid for rid, k, key in entries if k == kind}
        if not keys:
            continue
        daily = kind == "daily"
        pk = n.c("mor_mam", "ref_number") if daily else n.c("datafile", "id")
        table = n.t("mor_mam") if daily else n.df_table
        params = {f"p{i}": k for i, k in enumerate(keys)}
        slots = ",".join(f"%({k})s" for k in params)
        where = f" AND {n.c('datafile','status')}<>0" if kind == "hourly" else ""
        cur.execute(f"SELECT {pk} AS K FROM {table} WHERE {pk} IN ({slots}){where}", params)
        existing = {item["K"] for item in cur.fetchall()}
        pending.extend(rid for key, rid in keys.items() if key not in existing)
    return pending


async def reconcile(service):
    db = service.db
    sites = list(
        await db.scalars(select(R.site_id).where(R.effect["kind"].as_string().in_(admin.EFFECTS)).distinct())
    )
    for site in sites:
        try:
            m, c = await service._get_mapping_and_connection(site, user_facing=True)
            n = await service._get_kara_names(site, m, c)
            if not n:
                continue
            entries = (
                await db.execute(
                    select(R.request_id, R.effect["kind"].as_string(), R.effect["key"].as_string()).where(
                        R.site_id == site,
                        R.source == lc.source(c, m),
                        R.reviewer_id.is_(None),
                        R.effect["kind"].as_string().in_(admin.EFFECTS),
                        R.effect["legacy"].as_boolean().is_not(True),
                    )
                )
            ).all()
            ids = []
            for pos in range(0, len(entries), 500):
                ids.extend(
                    await asyncio.to_thread(s._run_kara_writeback_sync, c, n, candidates, entries[pos : pos + 500])
                )
        except Exception:
            await db.rollback()
            s.logger.warning("تطبیق حذف کارکرد سایت %s متوقف شد", site, exc_info=True)
            continue
        for rid in ids:
            try:
                m, c = await service._get_mapping_and_connection(site, user_facing=True)
                n = await service._get_kara_names(site, m, c)
                rec = await lc.locked(service, site, rid, c, m, admin=True)
                if not await apply(service, c, n, rec):
                    await db.rollback()
            except Exception:
                await db.rollback()
                s.logger.warning("حذف متناظر درخواست %s سایت %s انجام نشد", rid, site, exc_info=True)
