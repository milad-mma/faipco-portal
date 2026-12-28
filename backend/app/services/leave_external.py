"""External marks have portal references only. Never synthesize a KaraWeb WF row."""

import asyncio
from datetime import datetime
import jdatetime
from sqlalchemy import select, text
from app.services import leave_cancellation as lc, leave_guard as guard
from app.services import leave_request_service as s, kara_attendance_writeback as w
from app.services.kara_request_conflicts import RequestConflictError
from app.models.leave_request import LeaveRequestType, LeaveAdminChange
from app.services.leave_guard import require


def date_of(value):
    y, md = divmod(int(value), 10000)
    return jdatetime.date(y, md // 100, md % 100).togregorian()


def inbox_row(rec, owner):
    e = rec.effect
    return dict(
        RequestId=rec.request_id,
        EmpNo=s._to_personnel_code_int(owner),
        CardNo=e["card"],
        StartDate=datetime.combine(date_of(e["day"]), datetime.min.time()),
        EndDate=datetime.combine(date_of(e["end"]), datetime.min.time()) if e["daily"] else None,
        StartHour=e["time"],
        EndHour=None,
        Duration=str(e["duration"]),
        IsFinalApproved=None,
        _origin=e["origin"],
        _title=e["title"],
    )


async def catalog(db, site):
    groups = {}
    for t in await db.scalars(select(LeaveRequestType).where(LeaveRequestType.site_id == site)):
        if t.card_no and t.card_no > 0:
            groups.setdefault((not t.is_hourly, t.card_no), []).append(t)
    return {
        k: v[0].title
        for k, v in groups.items()
        if len(v) == 1
        and v[0].is_active
        and not v[0].is_forgotten_punch
        and not v[0].is_exit_permit
        and v[0].operation_id in (None, 3, 5)
    }


def describe(n, row, logs, proof, daily, emp, cards, prior=None):
    require(row["Emp_No"] == emp and row["BranchCode"] == (s._effective_branch(n.leave) or 1))
    if daily:
        require(row["Inc_Type"] not in (2, 6))
        day = row["S_Date"]
        end = row["E_Date"] or day
        key = row["RefNumber"]
        card = row["Type"]
        device = False
    else:
        day = end = row["Date"]
        key = row["Id"]
        card = row["Status"]
        require(card != 0 or row["Modify"] == 1)
        device = bool(
            (False, card) in cards
            and row["Modify"] == 0
            and row["ApplicationId"] == 32
            and (row["DeviceNumber"] or 0) > 0
            and ((not logs and row["Duration"] == 0 and card in (9, 17)) or prior == proof)
        )
    return dict(
        kind="external",
        origin="device" if device else "manual",
        daily=daily,
        key=str(key),
        day=day,
        end=end,
        time=None if daily else row["Time"],
        duration=0 if daily else row["Duration"],
        card=card,
        title=cards.get((daily, card), "ثبت روزانه" if daily else ("تردد دستی" if not card else "ثبت ساعتی")),
        proof=proof,
        table=n.t("mor_mam") if daily else n.df_table,
        owner=guard.digest(emp),
    )


def find(cur, n, emp, lo, hi, cards, known):
    result = []
    for daily in (True, False):
        group = "mor_mam" if daily else "datafile"
        table = n.t(group) if daily else n.df_table
        col = lambda k: n.c(group, k)
        pk = col("ref_number" if daily else "id")
        if daily:
            test = f"{col('s_date')}<=%(hi)s AND ISNULL({col('e_date')},{col('s_date')})>=%(lo)s AND ISNULL({col('inc_type')},0) NOT IN (2,6)"
            employee = col("emp_no")
        else:
            test = f"{n.df_date} BETWEEN %(lo)s AND %(hi)s AND ({col('status')}<>0 OR {col('modify')}=1)"
            employee = n.df_emp_no
        cur.execute(
            f"SELECT {pk} AS K FROM {table} WHERE {employee}=%(e)s AND {col('branch_code')}=%(b)s AND {test}",
            dict(e=emp, b=s._effective_branch(n.leave) or 1, lo=lo, hi=hi),
        )
        for item in cur.fetchall():
            k = item["K"]
            index = (daily, str(k))
            old = known.get(index)
            if old and old.reviewer_id:
                continue
            row, logs, proof = guard.snapshot(cur, n, "daily" if daily else "hourly", k)
            if old and old.stamp == proof and old.effect["kind"] in ("daily", "hourly", "forgotten"):
                continue
            if old and old.effect.get("stamp") == proof:
                continue
            e = describe(n, row, logs, proof, daily, emp, cards, old.effect.get("edited") if old else None)
            if e["day"] <= hi and e["end"] >= lo:
                result.append(e)
    return result


async def context(service, owner, write=False):
    db = service.db
    site = owner.site_id
    emp = s._to_personnel_code_int(owner)
    require(owner.is_active and owner.is_enabled and await s.unique_source_employee(db, site, emp) == owner)
    m, c = await service._get_mapping_and_connection(site, user_facing=True)
    n = await service._get_kara_names(site, m, c)
    require(n and n.can_read_hourly_marks and n.can_read_daily_marks)
    if write:
        await db.execute(select(s.Employee.id).where(s.Employee.id == owner.id).with_for_update())
    records = list(
        await db.scalars(
            select(lc.Receipt)
            .where(
                lc.Receipt.site_id == site,
                lc.Receipt.employee_id == owner.id,
                lc.Receipt.source == lc.source(c, m),
            )
            .order_by(lc.Receipt.request_id)
        )
    )
    known = {}
    for r in records:
        e = r.effect
        if e["kind"] in ("external", "daily", "hourly", "forgotten"):
            index = (e.get("daily", e["kind"] == "daily"), str(e["key"]))
            if index not in known or (not known[index].reviewer_id and (r.reviewer_id or e["kind"] != "external")):
                known[index] = r
    return m, c, n, emp, await catalog(db, site), records, known


def public(e):
    return {k: e[k] for k in ("day", "end", "title", "time", "duration", "origin", "proof", "card")}


async def listing(service, owner, ym, admin=False):
    m, c, n, emp, cards, records, known = await context(service, owner)
    require(1300 <= ym // 100 <= 1550 and 1 <= ym % 100 <= 12)
    lo, hi = ym * 100 + 1, ym * 100 + 31
    rows = await asyncio.to_thread(s._run_kara_writeback_sync, c, n, find, emp, lo, hi, cards, known)
    items = [dict(public(e), action=True) for e in rows if not admin or e["origin"] == "device"]
    for rec in records:
        e = rec.effect
        if rec.request_id >= 0 or not rec.history or e["day"] > hi or e["end"] < lo:
            continue
        if admin and e["origin"] != "device":
            continue
        items.append(
            dict(public(e), action=False, events=[{k: x[k] for k in ("stage", "note", "at")} for x in rec.history])
        )
    return dict(
        items=sorted(items, key=lambda x: x["day"], reverse=True),
        options=[dict(card=k, title=v) for (daily, k), v in cards.items() if not daily] if admin else [],
    )


def verify(cur, n, emp, e, cards, execution=False):
    daily = e["daily"]
    require(e["owner"] == guard.digest(emp) and e["table"] == (n.t("mor_mam") if daily else n.df_table))
    key = int(e["key"])
    if execution:
        require(e["origin"] == "manual")
        group = "mor_mam" if daily else "datafile"
        table = n.t(group) if daily else n.df_table
        pk = n.c(group, "ref_number" if daily else "id")
        cur.execute(f"SELECT {pk} AS K FROM {table} WITH (UPDLOCK,HOLDLOCK) WHERE {pk}=%(k)s", {"k": key})
        if not cur.fetchall():
            return
    row, logs, proof = guard.snapshot(cur, n, "daily" if daily else "hourly", key)
    if execution:
        if (
            not daily
            and e["card"] != 0
            and row["Emp_No"] == emp
            and row["Date"] == e["day"]
            and row["Time"] == e["time"]
            and row["BranchCode"] == (s._effective_branch(n.leave) or 1)
            and row["Status"] == row["Duration"] == 0
        ):
            return
        raise RequestConflictError(
            "برداشتن ثبت قبلی در کاراوب تأیید نشد. منابع انسانی باید رکورد اصلی را بررسی کند."
        )
    if proof != e["proof"]:
        raise RequestConflictError(
            "رکورد کاراوب تغییر کرده است. درخواست قبلی را رد کنید و گزارش را دوباره بررسی کنید."
        )
    fresh = describe(n, row, logs, proof, daily, emp, cards, e.get("edited"))
    require(all(e[k] == v for k, v in fresh.items()))
    return row, logs


def change_device(cur, n, emp, e, cards, actor, new_card=None, duration=0):
    require(
        e["origin"] == "device"
        and not e["daily"]
        and actor
        and actor != emp
        and n.can_write_hourly
        and n.has("log_datafile")
    )
    old, logs = verify(cur, n, emp, e, cards)
    if new_card is not None:
        require((False, new_card) in cards and 0 <= duration <= 2359 and duration % 100 < 60)
        require((new_card, duration) != (old["Status"], old["Duration"]))
    else:
        require(duration == 0)
    uid, name = w._log_user(cur, n, actor, [])
    _, today, now = w._now_parts()
    new = dict(old, Status=new_card or 0, Duration=duration, Checksum=0)
    cur.execute(
        f"UPDATE {n.df_table} SET [Status]=%(s)s,[Duration]=%(d)s,[Checksum]=0 OUTPUT INSERTED.[Id] AS K "
        "WHERE [Id]=%(k)s AND [Emp_No]=%(e)s AND [Date]=%(day)s AND [Time]=%(t)s AND [BranchCode]=%(b)s "
        "AND [ApplicationId]=32 AND [Modify]=0 AND [DeviceNumber]>0 AND [Status]=%(old)s",
        dict(
            s=new["Status"],
            d=duration,
            k=old["Id"],
            e=emp,
            day=e["day"],
            t=e["time"],
            b=old["BranchCode"],
            old=e["card"],
        ),
    )
    require(cur.fetchall() == [{"K": old["Id"]}])
    w._log_punch_change(
        cur,
        n,
        uid,
        name,
        (n.leave.application_id_value << w._EDITOR_SHIFT) | 32,
        today,
        now,
        old["Date"],
        emp,
        old["BranchCode"],
        old,
        new,
    )
    current, trail, proof = guard.snapshot(cur, n, "hourly", old["Id"])
    require(current == new and len(trail) == len(logs) + 1 and set(logs).issubset(trail))
    return proof


def edit_interval(cur, n, emp, e, duration):
    """The device minute is immutable. Derive which side of it is the gap."""
    from datetime import timedelta
    from app.services.kara_request_conflicts import _marked_interval

    day = date_of(e["day"])
    minute = w._hhmm_to_minutes(e["time"])
    ref = w._shift_ref(cur, n, emp, day, minute, minute + 1)
    bounds = ref if isinstance(ref, tuple) else None
    lo, hi = (bounds[0] - 180, bounds[1] + 360) if bounds else (0, 1439)
    days = {w._jalali_int(day + timedelta(days=k)): k for k in (-1, 0, 1)}
    cur.execute(
        f"SELECT {n.c('datafile','id')} AS K,{n.df_date} AS D,{n.df_time} AS T FROM {n.df_table} WITH (UPDLOCK,HOLDLOCK) "
        f"WHERE {n.df_emp_no}=%(e)s AND {n.df_date} BETWEEN %(lo)s AND %(hi)s",
        dict(e=emp, lo=min(days), hi=max(days)),
    )
    pairs = sorted((1440 * days[r["D"]] + w._hhmm_to_minutes(r["T"]), str(r["K"])) for r in cur.fetchall())
    pairs = [p for p in pairs if lo <= p[0] <= hi]
    times = [t for t, k in pairs]
    require(len(set(times)) == len(times) and (minute, e["key"]) in pairs)
    i = times.index(minute)
    a, b = _marked_interval(times, i, bounds)
    size = w._hhmm_to_minutes(duration)
    if a is None or b is None or b <= a or size > b - a:
        raise RequestConflictError("مدت انتخابی با شیفت و ترددهای مجاور قابل تطبیق نیست.")
    if size:
        if i % 2:
            b = a + size
        else:
            a = b - size

    def compact(t):
        return t % 1440 // 60 * 100 + t % 60

    return dict(
        StartDate=day + timedelta(days=a // 1440),
        StartHour=compact(a),
        EndHour=compact(b),
        EmpNo=emp,
        CardNo=e["card"],
        _editing_key=int(e["key"]),
    )


def edit_card(cur, n, c, emp, e, cards, actor, new_card, duration, forgotten):
    from app.services.kara_request_conflicts import assert_no_attendance_conflict

    require(e["origin"] == "device" and (False, new_card) in cards)
    requests = s._locked_request_rows(cur, c, n.leave, emp)
    candidate = edit_interval(cur, n, emp, e, duration)
    candidate["CardNo"] = new_card
    s.assert_no_request_overlap(requests, candidate, forgotten)
    assert_no_attendance_conflict(
        cur, n, candidate, jalali_int=w._jalali_int, shift_ref=w._shift_ref, for_approval=True
    )
    return change_device(cur, n, emp, e, cards, actor, new_card, duration)


async def start(service, owner, payload, user=None):
    db = service.db
    m, c, n, emp, cards, records, known = await context(service, owner, True)
    require(payload.note.strip())
    ym = payload.month
    require(1300 <= ym // 100 <= 1550 and 1 <= ym % 100 <= 12)
    rows = await asyncio.to_thread(
        s._run_kara_writeback_sync, c, n, find, emp, ym * 100 + 1, ym * 100 + 31, cards, known
    )
    matches = [e for e in rows if e["proof"] == payload.proof]
    if len(matches) != 1:
        raise RequestConflictError("این ثبت تغییر کرده یا در انتظار رسیدگی است. فهرست را تازه کنید.")
    e = matches[0]
    prior = known.get((e["daily"], e["key"]))
    if prior and prior.effect.get("edited") == e["proof"]:
        e["edited"] = e["proof"]
    rid = await db.scalar(text("SELECT nextval('leave_external_ref')"))
    rec = lc.Receipt(
        site_id=owner.site_id,
        employee_id=owner.id,
        request_id=rid,
        source=lc.source(c, m),
        effect=e,
        stamp=e["proof"],
        history=[],
    )
    db.add(rec)
    await db.flush()
    if not user:
        return await lc.process(service, owner, rid, payload.note)
    actor = await db.get(s.Employee, user.employee_id) if user.employee_id else None
    require(
        actor
        and actor.id != owner.id
        and actor.site_id in await service._same_source_site_ids(owner.site_id)
        and actor.is_active
        and actor.is_enabled
    )
    code = s._to_personnel_code_int(actor)
    require(await s.unique_source_employee(db, owner.site_id, code) == actor)
    require(payload.card > 0 and e["origin"] == "device")
    audit = LeaveAdminChange(
        site_id=owner.site_id,
        request_id=rid,
        user_id=user.id,
        action="device_edit",
        reason=payload.note.strip(),
        details=dict(before=e["proof"], card=payload.card, duration=payload.duration),
    )
    db.add(audit)
    await db.flush()
    forgotten, _ = await service._get_forgotten_context(owner.site_id)
    after = await asyncio.to_thread(
        s._run_kara_writeback_sync,
        c,
        n,
        edit_card,
        c,
        emp,
        e,
        cards,
        code,
        payload.card,
        payload.duration,
        forgotten,
    )
    rec.effect = dict(e, edited=after)
    rec.history = [dict(stage="edited", actor=actor.id, note=payload.note.strip(), at=w.kara_now().isoformat())]
    audit.details = dict(audit.details, after=after)
    await lc.persist(db)
    return dict(stage="edited")


async def transition(service, rec, c, n, code, actor, stage, previous):
    e = rec.effect
    require(rec.request_id < 0 and e["kind"] == "external")
    cards = await catalog(service.db, rec.site_id)
    if stage == "rejected":
        return stage
    if stage == "approved" and e["origin"] == "device":
        require(previous == "hr")
        restored = await asyncio.to_thread(s._run_kara_writeback_sync, c, n, change_device, code, e, cards, actor)
        rec.effect = dict(e, restored=restored)
    else:
        await asyncio.to_thread(s._run_kara_writeback_sync, c, n, verify, code, e, cards, previous == "execution")
        if stage == "approved" and previous == "hr":
            return "execution"
    return stage
