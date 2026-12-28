"""Portal-only routing. Only the last decision may reverse a verified effect."""

import asyncio
from datetime import datetime

from sqlalchemy import select
from app.models.leave_request import LeaveReceipt as Receipt
from app.services import leave_request_service as s
from app.services.leave_guard import digest, require, reverse


def source(c, m):
    return digest(
        [
            c.host,
            c.port,
            c.database_name,
            m.table_name,
            m.request_id_column,
            s._effective_branch(m),
            m.application_id_value,
            m.kara_schema,
        ]
    )


def stamp(row):
    # Reassignment is separately checked under lock when taking a decision.
    return digest({k: v for k, v in row.items() if not k.startswith("_")})


def read(cur, c, m, rid):
    rows = s._select_requests_sync(
        c, m, f"{s._quote(c.db_type,m.request_id_column)}=%(r)s", {"r": rid}, cursor=cur
    )
    require(len(rows) == 1)
    return rows[0]


async def persist(db):
    try:
        await db.commit()
    except Exception as exc:
        await db.rollback()
        raise s.LeaveRequestError(
            "ذخیره رسید پرتال ناموفق بود. پیش از تکرار، وضعیت کاراوب را بررسی کنید."
        ) from exc


async def insert(service, employee, c, m, values, **kwargs):
    capture = {}
    rid = await asyncio.to_thread(s._insert_request_sync, c, m, values, capture=capture, **kwargs)
    if c.db_type == s.DbType.mssql:
        service.db.add(
            Receipt(
                site_id=employee.site_id,
                employee_id=employee.id,
                request_id=rid,
                source=source(c, m),
                stamp=capture["stamp"],
                effect={"kind": "new", "wf": capture["wf"]},
                history=[],
            )
        )
        await persist(service.db)
    return rid


async def locked(service, site, rid, c, m, row=None, *, cancel=False, admin=False):
    rec = await service.db.scalar(
        select(Receipt)
        .where(Receipt.site_id == site, Receipt.request_id == rid)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not rec and row and c.db_type == s.DbType.mssql:
        rec = await legacy(service, site, c, m, row)
    if (
        c.db_type != s.DbType.mssql
        or not rec
        or rec.source != source(c, m)
        or (row and rec.stamp != stamp(row))
        or (
            not cancel
            and (rec.reviewer_id or (not admin and rec.effect["kind"] not in ("new", "forwarded", "waiting")))
        )
    ):
        raise s.LeaveRequestError("درخواست فاقد رسید معتبر پرتال، در حال ابطال یا تغییرکرده است.")
    return rec


def wf_stamp(cur, n, rid):
    cur.execute(
        f"SELECT * FROM {n.requests_table} WITH (UPDLOCK,HOLDLOCK) " f"WHERE {n.requests_id}=%(r)s", {"r": rid}
    )
    rows = cur.fetchall()
    require(len(rows) == 1)
    return digest(rows[0])


def check(cur, n, c, rec):
    rid = rec.request_id
    require(wf_stamp(cur, n, rid) == rec.effect.get("wf"))
    row = read(cur, c, n.leave, rid)
    require(stamp(row) == rec.stamp and row.get("AcceptCode") != 22)
    cur.execute(
        f"SELECT [StateId] FROM {n.t('wf_request_state')} WITH (UPDLOCK,HOLDLOCK) "
        f"WHERE {n.c('wf_request_state','request_id')}=%(r)s",
        {"r": rid},
    )
    require(not cur.fetchall())
    return row


def mutate(cur, n, c, rec, expected, action, args):
    m = n.leave
    rid = rec.request_id
    row = check(cur, n, c, rec)
    require(row == expected and row["IsFinalApproved"] is None)
    if action == "route":
        require(n.can_write_moveup)
        actor, hr, note = args
        require(rec.effect["kind"] == "new")
        s._check_attendance_conflicts(cur, n, dict(row, _point=True))
        s.kara_wb.move_up_to(cur, n, row, actor, hr)
        s._review(cur, c, m, rid, actor, note)
        require(read(cur, c, m, rid)["CurEmpNo"] == hr)
    elif action == "reassign":
        require(s.kara_wb.reassign_current_approver(cur, n, rid, *args))
    else:
        require(rec.effect["kind"] == "new")
        q = lambda k: s._quote(c.db_type, k)
        branch, params = s._branch_filter_sql(q, m)
        where = f"WHERE {n.requests_id}=%(r)s AND {q(m.is_final_approved_column)} IS NULL {branch}"
        if action == "delete":
            require(not rec.effect.get("legacy"))
            # Never cascade manual reviews, attachments or workflow history.
            for table, col in [
                (m.wf_reviews_table_name, m.wf_reviews_request_id_column),
                (m.wf_moveup_table_name, n.raw("wf_moveup", "request_id")),
                (m.wf_attachment_table_name, n.raw("wf_attachment", "request_id")),
                (m.wf_parallel_approval_table_name, n.raw("wf_parallel", "request_id")),
            ]:
                if table:
                    cur.execute(
                        f"SELECT TOP 1 1 AS X FROM {q(table)} WITH (UPDLOCK,HOLDLOCK) " f"WHERE {q(col)}=%(r)s",
                        {"r": rid},
                    )
                    require(not cur.fetchone())
            cur.execute(
                f"DELETE FROM {n.requests_table} OUTPUT DELETED.{n.requests_id} AS Rid {where}",
                dict(params, r=rid),
            )
            require(cur.fetchall() == [{"Rid": rid}])
            return None
        require(action == "edit")
        changes, cards = args
        sets = ", ".join(f"{q(k)}=%({i})s" for i, k in enumerate(changes))
        cur.execute(
            f"UPDATE {n.requests_table} SET {sets} {where}",
            {**params, "r": rid, **{str(i): v for i, v in enumerate(changes.values())}},
        )
        updated = read(cur, c, m, rid)
        require(updated["IsFinalApproved"] is None)
        if updated["CardNo"] not in cards and not s.kara_wb.is_exit_permit(updated):
            rows = s._locked_request_rows(cur, c, m, row["EmpNo"])
            s.assert_no_request_overlap(rows, updated, cards, exclude_id=rid)
            s._check_attendance_conflicts(cur, n, updated)
    return stamp(read(cur, c, m, rid)), wf_stamp(cur, n, rid)


async def change(service, site, c, m, row, action, *args):
    rec = await locked(service, site, row["RequestId"], c, m, row)
    owner = await s.unique_source_employee(service.db, site, row["EmpNo"])
    if not owner or owner.id != rec.employee_id:
        raise s.LeaveRequestError("مالکیت درخواست تأیید نشد.")
    n = await service._get_kara_names(site, m, c)
    try:
        result = await asyncio.to_thread(s._run_kara_writeback_sync, c, n, mutate, c, rec, row, action, args)
    except s.RequestConflictError as exc:
        raise s.LeaveRequestError(str(exc)) from exc
    except Exception as exc:
        raise s.LeaveRequestError("نتیجه تغییر تأیید نشد. پیش از تکرار، وضعیت کاراوب را بررسی کنید.") from exc
    if result:
        rec.stamp, raw = result
        rec.effect = dict(rec.effect, wf=raw)
    if action in ("route", "delete"):
        rec.effect = dict(rec.effect, kind="forwarded" if action == "route" else "deleted")
    if action != "reassign":
        await persist(service.db)
    return True


def finalize(cur, n, c, rec, owner_code, actor, created):
    row = check(cur, n, c, rec)
    require(row["EmpNo"] == owner_code and n.has("wf_requests", "accept_code"))
    expected = dict(row, AcceptCode=22)
    if "_Legacy" in expected:
        expected["_Legacy"] = 0  # computed by origin_sql when a request becomes cancelled
    reverse(cur, n, row, actor, n.leave.application_id_value, rec.effect)
    rid = rec.request_id
    table = n.t("wf_request_state")
    col = n.c("wf_request_state", "request_id")
    for code, who, at in [(21, owner_code, datetime.fromisoformat(created)), (22, actor, s.kara_wb.kara_now())]:
        cur.execute(
            f"INSERT INTO {table} ({col},[StateId],[ChangeEmp_No],[ChangeDate]) "
            "VALUES (%(r)s,%(k)s,%(e)s,%(d)s)",
            dict(r=rid, k=code, e=who, d=at),
        )
    s.kara_wb._set_accept_code(cur, n, rid, 22)
    after = read(cur, c, n.leave, rid)
    require(after == expected)
    cur.execute(f"SELECT [StateId] AS Code FROM {table} WHERE {col}=%(r)s ORDER BY [StateId]", {"r": rid})
    require([r["Code"] for r in cur.fetchall()] == [21, 22])
    return stamp(after), row.get("_restored")


ELIGIBLE = {"daily", "hourly", "forgotten", "waiting", "exit", "forwarded"}


async def notify(db, rec, target, stage, seq):
    from app.services.push_dispatch import business_event_key, enqueue_event_push

    labels = {
        "execution": "نیازمند اقدام منابع انسانی",
        "supervisor": "در انتظار سرپرست",
        "hr": "در انتظار منابع انسانی",
        "approved": "تأیید و اعمال شد",
        "rejected": "رد شد",
    }
    body = await s.notification_templates.render(db, rec.site_id, "leave.cancellation", stage=labels[stage])
    ids = set(await db.scalars(select(s.User.id).where(s.User.employee_id == target, s.User.is_active.is_(True))))
    url = "/leave-requests?tab=pending" if target != rec.employee_id else "/leave-requests?tab=my-requests"
    if rec.request_id < 0 and target == rec.employee_id:
        url = f"/monthly-attendance?year={rec.effect['day']//10000}&month={rec.effect['day']//100%100}"
    await enqueue_event_push(
        db,
        ids,
        url,
        body,
        event_key=business_event_key("leave", rec.request_id, f"{rec.site_id}.{seq}.{target}", f"cancel_{stage}"),
    )


def current_month():
    return s.kara_wb._jalali_int(s.kara_wb.kara_now().date()) // 100


def current_range(start, end=None):
    if not start:
        return False

    def month(value):
        return (value if isinstance(value, int) else s.kara_wb._jalali_int(s.kara_wb._to_date(value))) // 100

    return month(start) == month(end or start) == current_month()


def check_month(start, end=None):
    if not current_range(start, end):
        raise s.LeaveRequestError("درخواست ابطال فقط برای کارکرد ماه جاری مجاز است.")


async def process(service, actor, rid, note, *, decision=None):
    db = service.db
    site = decision.site_id if decision else actor.site_id
    require(actor.is_active and actor.is_enabled)
    m, c = await service._get_mapping_and_connection(site, user_facing=True)
    if not decision and not await db.get(Receipt, (site, rid)) and c.db_type == s.DbType.mssql:
        rows = await asyncio.to_thread(
            s._select_requests_sync, c, m, f"{s._quote(c.db_type,m.request_id_column)}=%(r)s", {"r": rid}
        )
        require(
            len(rows) == 1
            and rows[0]["EmpNo"] == s._to_personnel_code_int(actor)
            and legacy_kind(rows[0]) == "waiting"
        )
        await legacy(service, site, c, m, rows[0])
    rec = await locked(service, site, rid, c, m, cancel=True)
    external = rid < 0 and rec.effect["kind"] == "external"
    require(external or rec.effect["kind"] in ELIGIBLE)
    if external:
        require(decision or not rec.history)
    elif decision:
        require(decision.stage in ("supervisor", "hr"))
    owner = await db.get(s.Employee, rec.employee_id)
    require(owner and owner.site_id == site and owner.is_active and owner.is_enabled)
    code = s._to_personnel_code_int(owner)
    require(await s.unique_source_employee(db, site, code) == owner)
    if decision:
        require(rec.reviewer_id == actor.id and actor.id != owner.id and rec.history)
        last = rec.history[-1]
        require(last["stage"] == decision.stage and len(rec.history) == decision.sequence)
    else:
        require(actor.id == owner.id and not rec.reviewer_id and note.strip())
    manager = await service._resolve_approver_emp_no(owner, m, c)
    hr = await service._get_hr_officer_emp_no(site)
    if not hr or len({code, manager, hr}) != 3:
        raise s.LeaveRequestError("سرپرست و مسئول منابع انسانی باید فعال و مستقل از یکدیگر و متقاضی باشند.")
    supervisor = await s.unique_source_employee(db, site, manager)
    officer = await s.unique_source_employee(db, site, hr)
    require(supervisor and officer and supervisor.is_enabled and officer.is_enabled)
    require(officer.site_id == site)
    require(actor.id in {owner.id, supervisor.id, officer.id})
    n = await service._get_kara_names(site, m, c)
    if not decision:
        if not external:
            row = await asyncio.to_thread(s._run_kara_writeback_sync, c, n, check, c, rec)
            require(row["EmpNo"] == code)
            check_month(row.get("StartDate"), row.get("EndDate"))
        else:
            check_month(rec.effect["day"], rec.effect["end"])
        stage = "supervisor"
        target = supervisor.id
    else:
        require(actor.id == (supervisor.id if decision.stage == "supervisor" else officer.id))
        if decision.stage == "hr":
            require(last["actor"] != actor.id)
        stage = ("hr" if decision.stage == "supervisor" else "approved") if decision.approved else "rejected"
        target = officer.id if stage == "hr" else None
    pending_write = False
    if external:
        from app.services import leave_external

        previous = decision.stage if decision else None
        if previous in ("hr", "execution"):
            supervisor_event = next(x for x in reversed(rec.history) if x["stage"] == "hr")
            require(supervisor_event["actor"] != actor.id)
        manual_action = bool(getattr(decision, "apply_manual", False))
        if manual_action:
            require(
                previous in ("hr", "execution")
                and stage == "approved"
                and actor.id == officer.id
                and rec.effect["origin"] == "manual"
                and supervisor_event["actor"] == supervisor.id
            )
        pending_write = stage == "approved" and (manual_action or rec.effect["origin"] == "device")
        if not pending_write:
            stage = await leave_external.transition(service, rec, c, n, code, hr, stage, previous, manual_action)
        if stage == "execution":
            target = officer.id
    event = dict(stage=stage, actor=actor.id, note=note.strip(), at=s.kara_wb.kara_now().isoformat())
    if external and stage == "approved":
        event["operation"] = "portal" if manual_action or rec.effect["origin"] == "device" else "verified"
    rec.history = [*rec.history, event]
    rec.reviewer_id = target
    await notify(db, rec, target or owner.id, stage, len(rec.history))
    if stage in ("hr", "execution"):
        await notify(db, rec, owner.id, stage, len(rec.history))
    await db.flush()
    if pending_write:
        await leave_external.transition(service, rec, c, n, code, hr, stage, previous, manual_action)
    if stage == "approved" and not external:
        rec.stamp, restored = await asyncio.to_thread(
            s._run_kara_writeback_sync, c, n, finalize, c, rec, code, hr, rec.history[-3]["at"]
        )
        rec.effect = dict(rec.effect, kind="cancelled", previous=rec.effect["kind"], restored=restored)
    await persist(db)
    return {"stage": stage}


async def annotate(service, employee, c, m, rows, items):
    receipts = {
        r.request_id: r
        for r in await service.db.scalars(
            select(Receipt).where(Receipt.employee_id == employee.id, Receipt.site_id == employee.site_id)
        )
    }
    origin = source(c, m)
    for row, item in zip(rows, items):
        rec = receipts.get(row["RequestId"])
        valid = rec and rec.source == origin and rec.stamp == stamp(row)
        item["can_delete"] = bool(
            valid and not rec.effect.get("legacy") and rec.effect["kind"] == "new" and item["status"] == "pending"
        )
        item["can_cancel"] = bool(valid and rec.effect["kind"] in ELIGIBLE and not rec.reviewer_id)
        if not rec and legacy_kind(row) == "waiting":
            item["can_cancel"] = True
        item["can_cancel"] = item["can_cancel"] and current_range(row.get("StartDate"), row.get("EndDate"))
        if valid and rec.history:
            item["cancellation_stage"] = rec.history[-1]["stage"]
            item["cancellation_events"] = [{k: e[k] for k in ("stage", "at", "note")} for e in rec.history]


async def inbox(service, actor, rid=None, history=False):
    from sqlalchemy import cast
    from sqlalchemy.dialects.postgresql import JSONB

    sites = await service._same_source_site_ids(actor.site_id)
    condition = (
        (cast(Receipt.history, JSONB).contains([{"actor": actor.id}]) & (Receipt.employee_id != actor.id))
        if history
        else Receipt.reviewer_id == actor.id
    )
    query = select(Receipt).where(Receipt.site_id.in_(sites), condition)
    if rid is not None:
        query = query.where(Receipt.request_id == rid)
    groups = {}
    for rec in await service.db.scalars(query):
        groups.setdefault(rec.site_id, {})[rec.request_id] = rec
    found = []
    for site, group in groups.items():
        m, c = await service._get_mapping_and_connection(site, user_facing=True)
        origin = source(c, m)
        from app.services.leave_external import inbox_row, display_title
        titles = {}

        for key, rec in group.items():
            if key >= 0 or rec.source != origin or rec.effect["kind"] != "external":
                continue
            owner = await service.db.get(s.Employee, rec.employee_id)
            if (
                not owner
                or owner.site_id != site
                or digest(s._to_personnel_code_int(owner)) != rec.effect["owner"]
            ):
                continue
            if not history:
                reviewer = await current_reviewer(service, rec, m, c)
                if not reviewer or reviewer.id != actor.id:
                    continue
            for i, event in enumerate(rec.history):
                if event["stage"] == "edited" or (
                    event["actor"] != actor.id if history else i != len(rec.history) - 1
                ):
                    continue
                first = rec.history[0]
                title = rec.effect["title"]
                if title == "ثبت روزانه":
                    names = await service._get_kara_names(site, m, c)
                    title = await display_title(c, names, rec.effect, titles)
                found.append(
                    dict(
                        inbox_row(rec, owner),
                        _title=title,
                        _cancel=(site, i + 1, event, first, history),
                        SubmittingDate=datetime.fromisoformat(first["at"]),
                        ApprovalDate=datetime.fromisoformat(event["at"]) if history else None,
                    )
                )
        ids = [key for key in group if key >= 0]
        for start in range(0, len(ids), 500):
            params = {f"x{i}": k for i, k in enumerate(ids[start : start + 500])}
            slots = ",".join(f"%({k})s" for k in params)
            rows = await asyncio.to_thread(
                s._select_requests_sync, c, m, f"{s._quote(c.db_type,m.request_id_column)} IN ({slots})", params
            )
            for row in rows:
                rec = group[row["RequestId"]]
                if rec.source != origin or stamp(row) != rec.stamp:
                    continue
                if not history:
                    try:
                        reviewer = await current_reviewer(service, rec, m, c)
                    except s.LeaveRequestError:
                        continue
                    if not reviewer or reviewer.id != actor.id:
                        continue
                for i, event in enumerate(rec.history):
                    if event["actor"] != actor.id if history else i != len(rec.history) - 1:
                        continue
                    first = next(e for e in reversed(rec.history[: i + 1]) if e["stage"] == "supervisor")
                    found.append(
                        dict(
                            row,
                            _cancel=(site, i + 1, event, first, history),
                            SubmittingDate=datetime.fromisoformat(first["at"]),
                            ApprovalDate=datetime.fromisoformat(event["at"]) if history else None,
                        )
                    )
    return found


def decorate(row, item):
    if "_cancel" not in row:
        return
    site, seq, event, first, history = row["_cancel"]
    stage = event["stage"]
    item.update(
        cancellation_site=site,
        cancellation_sequence=seq,
        cancellation_stage=stage,
        description="علت ابطال: " + first["note"],
        manager_idea=event["note"] if history else None,
        external_origin=row.get("_origin"),
        type_title="ابطال "
        + (row.get("_title") or item.get("type_title") or "درخواست")
        + ({"device": "", "manual": " · نیازمند اقدام منابع انسانی"}.get(row.get("_origin"), "")),
        awaiting_hr=False,
        accept_code=None,
        as_substitute_for_name=None,
        status=("rejected" if stage == "rejected" else "approved") if history else "pending",
    )


async def count_rows(service, actor, rows):
    sites = await service._same_source_site_ids(actor.site_id)
    R = Receipt
    ids = {r.get("Rid", r.get("RequestId")) for r in rows}
    records = await service.db.execute(
        select(R.request_id, R.reviewer_id, R.effect["kind"].as_string(), R.stamp).where(
            R.site_id.in_(sites), (R.reviewer_id == actor.id) | R.request_id.in_(ids)
        )
    )
    known = set()
    actionable = {}
    count = 0
    for rid, reviewer, kind, proof in records:
        known.add(rid)
        if reviewer == actor.id:
            count += 1
        if not reviewer and kind in ("forwarded", "new"):
            actionable[rid] = proof
    visible = []
    for row in rows:
        rid = row.get("Rid", row.get("RequestId"))
        if row.get("AcceptCode") in (21, 22):
            continue
        if rid not in known and row.get("_Legacy"):
            visible.append(row)
        elif rid in actionable and ("Rid" in row or actionable[rid] == stamp(row)):
            visible.append(row)
    return visible, count


async def queue_decision(service, rec, row, approved, forgotten, note):
    """Persist the decision notification with its receipt; no provider calls."""
    from app.services.push_dispatch import business_event_key, enqueue_event_push

    db = service.db
    kind = ("forgotten_" if forgotten else "") + ("approved" if approved else "rejected")
    key = "leave." + kind if forgotten else "leave.requester_" + kind
    if rec.effect["kind"] == "waiting" and not rec.effect.get("direct"):
        key = "leave.waiting"
    try:
        async with db.begin_nested():
            values = await service._push_vars(rec.site_id, row, None if approved else note)
            body = await s.notification_templates.render(db, rec.site_id, key, **values)
            ids = set(
                await db.scalars(
                    select(s.User.id).where(s.User.employee_id == rec.employee_id, s.User.is_active.is_(True))
                )
            )
            await enqueue_event_push(
                db,
                ids,
                "/leave-requests?tab=my-requests",
                body,
                event_key=business_event_key("leave", rec.request_id, f"{rec.site_id}.{rec.stamp[:20]}", kind),
            )
    except Exception:
        rec.effect = dict(rec.effect, notification_failed=True)
        s.logger.warning("ثبت اعلان تصمیم ناموفق بود، رسید تصمیم نگهداری می‌شود", exc_info=True)


async def current_reviewer(service, rec, m, c):
    owner = await service.db.get(s.Employee, rec.employee_id)
    if not owner or owner.site_id != rec.site_id or not owner.is_active or not owner.is_enabled:
        return None
    if rec.history[-1]["stage"] in ("hr", "execution"):
        code = await service._get_hr_officer_emp_no(rec.site_id)
    else:
        code = await service._resolve_approver_emp_no(owner, m, c)
    employee = await s.unique_source_employee(service.db, rec.site_id, code) if code else None
    previous = rec.history[-1]["actor"]
    if rec.history[-1]["stage"] == "execution":
        previous = rec.history[-2]["actor"]
    if not employee or not employee.is_enabled or employee.id in (owner.id, previous):
        return None
    return employee


async def reroute(service, site, m, c, from_codes, requesters, hr_only, reason, user):
    """Use the existing reassignment operation and history. No external writes."""
    changed = 0
    query = (
        select(Receipt)
        .where(Receipt.site_id == site, Receipt.reviewer_id.is_not(None))
        .order_by(Receipt.request_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    for rec in await service.db.scalars(query):
        if rec.source != source(c, m):
            continue
        stage = rec.history[-1]["stage"]
        if hr_only and stage not in ("hr", "execution"):
            continue
        old = await service.db.get(s.Employee, rec.reviewer_id)
        owner = await service.db.get(s.Employee, rec.employee_id)
        if not old or not owner:
            continue
        try:
            previous = s._to_personnel_code_int(old)
            if from_codes is not None and previous not in from_codes:
                continue
            if requesters is not None and s._to_personnel_code_int(owner) not in requesters:
                continue
            target = await current_reviewer(service, rec, m, c)
        except s.LeaveRequestError:
            continue
        if not target or target.id == old.id:
            continue
        rec.reviewer_id = target.id
        service.db.add(
            s.LeaveRequestReassignment(
                site_id=site,
                request_id=rec.request_id,
                from_emp_no=previous,
                to_emp_no=s._to_personnel_code_int(target),
                reason=("ارجاع ابطال " + reason)[:200],
                by_user_id=user,
            )
        )
        await notify(service.db, rec, target.id, stage, len(rec.history))
        changed += 1
    return changed


def origin_sql(m, q):
    """Read legacy WF submission attributes. Never grant ownership of an attendance row."""
    n = s.KaraNames(m)
    branch = q(m.branch_code_column) if getattr(m, "branch_code_column", None) else "1"
    result = f"{branch} AS [_Branch], "
    if not all(n.has("wf_requests", role) for role in ("submitted_by", "requested_time", "accept_code")):
        return result + "0 AS [_Legacy], "
    app = int(m.application_id_value)
    return result + (
        f"CASE WHEN {q(m.application_id_column)}={app} AND {app}>0 "
        f"AND {n.c('wf_requests','submitted_by')}={q(m.emp_no_column)} "
        f"AND {q(m.is_first_time_shift_column)}=0 "
        f"AND {n.c('wf_requests','requested_time')}={q(m.duration_column)} "
        f"AND ISNULL({n.c('wf_requests','accept_code')},0) NOT IN (21,22) "
        "THEN 1 ELSE 0 END AS [_Legacy], "
    )


def legacy_kind(row):
    if not row.get("_Legacy") or row.get("AcceptCode") in (21, 22):
        return None
    if row["IsFinalApproved"] is None:
        return "new"
    if not row["IsFinalApproved"]:
        return "rejected"
    return "waiting" if row.get("AcceptCode") == 8 else "unowned"


async def legacy(service, site, c, m, row):
    from sqlalchemy.dialects.postgresql import insert

    kind = legacy_kind(row)
    if not kind:
        return None
    owner = await s.unique_source_employee(service.db, site, row["EmpNo"])
    if not owner or owner.site_id != site:
        return None
    n = await service._get_kara_names(site, m, c)
    rid = row["RequestId"]

    def verify(cur, n):
        raw = wf_stamp(cur, n, rid)
        require(read(cur, c, m, rid) == row)
        return raw

    try:
        raw = await asyncio.to_thread(s._run_kara_writeback_sync, c, n, verify)
    except s.RequestConflictError as exc:
        raise s.LeaveRequestError(str(exc)) from exc
    await service.db.execute(
        insert(Receipt)
        .values(
            site_id=site,
            request_id=rid,
            employee_id=owner.id,
            source=source(c, m),
            stamp=stamp(row),
            effect={"kind": kind, "wf": raw, "legacy": True},
            history=[],
        )
        .on_conflict_do_nothing()
    )
    return await service.db.scalar(
        select(Receipt)
        .where(Receipt.site_id == site, Receipt.request_id == rid)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def restored_proofs(db, rec, delayed=False):
    keys = await db.scalars(
        select(Receipt.effect["restored"].as_string()).where(
            Receipt.employee_id == rec.employee_id,
            Receipt.site_id == rec.site_id,
            Receipt.source == rec.source,
            Receipt.effect["restored"].as_string().is_not(None),
            Receipt.request_id > 0 if delayed else True,
        )
    )
    return {k for k in keys if k}


async def insert_batch(service, employee, c, m, batch, cards):
    """Keep both punches in one source transaction even if the second conflicts."""

    def insert_all():
        conn = s._connect(c)
        results = []
        try:
            for values in batch:
                capture = {}
                rid = s._insert_request_sync(c, m, values, forgotten_cards=cards, capture=capture, shared=conn)
                results.append((rid, capture))
            conn.commit()
            return results
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    results = await asyncio.to_thread(insert_all)
    for rid, capture in results:
        service.db.add(
            Receipt(
                site_id=employee.site_id,
                employee_id=employee.id,
                request_id=rid,
                source=source(c, m),
                stamp=capture["stamp"],
                effect={"kind": "new", "wf": capture["wf"]},
                history=[],
            )
        )
    await persist(service.db)
    return [rid for rid, _ in results]
