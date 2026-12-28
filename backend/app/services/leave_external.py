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


def daily_title(cur, n, card, branch):
    if not getattr(n.leave, "card_lookup_desc_column", None):
        return None
    scope = f" AND {n.c('cards','branch_code')}=%(b)s" if n.has("cards", "branch_code") else ""
    cur.execute(
        f"SELECT {n.cards_title} AS Title FROM {n.cards_table} WITH (HOLDLOCK) "
        f"WHERE {n.cards_no}=%(card)s AND {n.c('cards','is_day')}=1{scope}",
        dict(card=card, b=branch),
    )
    titles = {" ".join((x["Title"] or "").split()).replace("ي", "ی").replace("ك", "ک") for x in cur.fetchall()}
    if len(titles) != 1:
        return None
    title = titles.pop()
    if "غیبت" in title:
        return "غیبت"
    return title or None


def manual_hourly(row, logs, cards):
    # A mark on a real punch can be cleared. A manually entered punch never can.
    return (
        row["Modify"] == 0
        and (row["DeviceNumber"] or 0) > 0
        and row["Status"] > 0
        and (False, row["Status"]) in cards
        and row["ApplicationId"] in (1, 65568)
        and bool(logs)
    )


def classify(cur, n, row, logs, proof, daily, emp, cards, prior=None):
    e = describe(n, row, logs, proof, daily, emp, cards, prior)
    if daily:
        title = daily_title(cur, n, e["card"], row["BranchCode"])
        if not title or not (
            (True, e["card"]) in cards or any(word in title for word in ("غیبت", "مرخصی", "ماموریت", "مأموریت"))
        ):
            return None
        e["title"] = title
    elif e["origin"] != "device" and not manual_hourly(row, logs, cards):
        return None
    if not daily and e["origin"] == "manual":
        L = lambda k: n.c("log_datafile", k)
        cur.execute(
            f"SELECT {L('old_time')} AS OldT,{L('new_time')} AS NewT,{L('old_status')} AS OldS,{L('new_status')} AS NewS "
            f"FROM {n.t('log_datafile')} WITH (UPDLOCK,HOLDLOCK) WHERE {L('emp_no')}=%(e)s AND {L('io_date')}=%(d)s "
            f"AND {L('branch_code')}=%(b)s AND ({L('old_time')}=%(t)s OR {L('new_time')}=%(t)s)",
            dict(e=emp, d=e["day"], t=e["time"], b=row["BranchCode"]),
        )
        history = cur.fetchall()
        if not history or any(r["OldT"] != e["time"] or r["NewT"] != e["time"] for r in history):
            return None
        if not any(r["OldS"] == 0 and r["NewS"] == e["card"] for r in history):
            return None
    e["qualified"] = True
    return e


def find(cur, n, emp, lo, hi, cards, known):
    result = []
    for daily in (True, False):
        group = "mor_mam" if daily else "datafile"
        table = n.t(group) if daily else n.df_table
        col = lambda k: n.c(group, k)
        pk = col("ref_number" if daily else "id")
        if daily:
            test = f"{col('s_date')}<=%(hi)s AND ISNULL({col('e_date')},{col('s_date')})>=%(lo)s AND ISNULL({col('inc_type')},0)=0"
            employee = col("emp_no")
        else:
            test = f"{n.df_date} BETWEEN %(lo)s AND %(hi)s AND {col('status')}>0 AND {col('modify')}=0 AND {col('device_number')}>0"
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
            e = classify(cur, n, row, logs, proof, daily, emp, cards, old.effect.get("edited") if old else None)
            if not e:
                continue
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


async def display_title(c, n, e, titles):
    # Resolve legacy captions without changing the saved evidence.
    if e["daily"] and e["title"] == "ثبت روزانه":
        card = e["card"]
        if card not in titles:
            titles[card] = await asyncio.to_thread(
                s._run_kara_writeback_sync, c, n, daily_title, card, s._effective_branch(n.leave) or 1
            )
        return titles[card] or e["title"]
    return e["title"]


async def listing(service, owner, ym, admin=False):
    m, c, n, emp, cards, records, known = await context(service, owner)
    require(1300 <= ym // 100 <= 1550 and 1 <= ym % 100 <= 12)
    lo, hi = ym * 100 + 1, ym * 100 + 31
    rows = await asyncio.to_thread(s._run_kara_writeback_sync, c, n, find, emp, lo, hi, cards, known)
    items = [
        dict(public(e), action=True)
        for e in rows
        if (e["origin"] == "device" if admin else lc.current_range(e["day"], e["end"]))
    ]
    titles = {}
    for rec in records:
        e = rec.effect
        if rec.request_id >= 0 or not rec.history or e["day"] > hi or e["end"] < lo:
            continue
        if not e["daily"] and not e["card"]:
            continue
        if admin and e["origin"] != "device":
            continue
        e = dict(e, title=await display_title(c, n, e, titles))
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
    if e.get("qualified"):
        fresh = classify(cur, n, row, logs, proof, daily, emp, cards, e.get("edited"))
        require(fresh)
    else:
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
    if not user:
        lc.check_month(e["day"], e["end"])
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


def finish_manual(cur, n, emp, e, cards, actor):
    # Only called from the role-checked HR decision. Never remove a DataFile row.
    require(actor and actor != emp and e["origin"] == "manual" and e["owner"] == guard.digest(emp))
    daily = e["daily"]
    table = n.t("mor_mam") if daily else n.df_table
    require(table == e["table"] and (daily or e["card"] > 0))
    key = int(e["key"])
    pk = n.c("mor_mam", "ref_number") if daily else n.c("datafile", "id")
    cur.execute(f"SELECT {pk} AS K FROM {table} WITH (UPDLOCK,HOLDLOCK) WHERE {pk}=%(k)s", {"k": key})
    if not cur.fetchall():
        return "already_removed"
    row, logs, proof = guard.snapshot(cur, n, "daily" if daily else "hourly", key)
    if not daily and row["Status"] == row["Duration"] == 0:
        verify(cur, n, emp, e, cards, True)
        return "already_removed"
    if proof != e["proof"]:
        raise RequestConflictError("ثبت اولیه تغییر کرده است. ابطال خودکار انجام نشد.")
    fresh = classify(cur, n, row, logs, proof, daily, emp, cards)
    require(
        fresh
        and fresh["origin"] == "manual"
        and fresh["card"] == e["card"]
        and fresh["day"] == e["day"]
        and fresh["end"] == e["end"]
    )
    if e.get("qualified"):
        require(fresh == e)
    require(n.has("log_mor_mam" if daily else "log_datafile"))
    # Use only the mapped HR user's own active identity for this exceptional operation.
    U = lambda k: n.c("users", k)
    cur.execute(
        f"SELECT {U('user_id')} AS UIDKey,{U('username')} AS LoginName FROM {n.t('users')} "
        f"WHERE {U('emp_no')}=%(e)s AND {U('is_active')}=1",
        dict(e=actor),
    )
    actors = cur.fetchall()
    if len(actors) != 1:
        raise RequestConflictError("برای ثبت ابطال، حساب فعال و یکتای مسئول منابع انسانی در کاراوب لازم است.")
    uid, name = str(actors[0]["UIDKey"]), actors[0]["LoginName"]
    app = n.leave.application_id_value
    if daily:
        require(row["Inc_Type"] in (None, 0))
        cur.execute(
            f"DELETE FROM {table} OUTPUT DELETED.{pk} AS Removed WHERE {pk}=%(k)s AND {n.c('mor_mam','emp_no')}=%(e)s",
            dict(k=key, e=emp),
        )
        require(cur.fetchall() == [{"Removed": key}])
        fields = "Emp_No S_Date S_DateStandard E_Date E_DateStandard Requested StandardRequested Issue_Date Type Babat Inc_Type BranchCode"
        log = dict(zip("e sd sds ed eds rq sr is ty bb it b".split(), (row[k] for k in fields.split())))
        w._log_mor_mam(cur, n, dict(log, u=uid, serial=row.get("SerialNumber")), key, 3, name, app)
        cur.execute(f"SELECT {pk} AS K FROM {table} WHERE {pk}=%(k)s", dict(k=key))
        require(not cur.fetchall())
    else:
        require(manual_hourly(row, logs, cards))
        _, today, now = w._now_parts()
        w._update_punch(cur, n, row, emp, date_of(e["day"]), 0, 0, uid, name, app, today, now, restore=True)
        after, trail, _ = guard.snapshot(cur, n, "hourly", key)
        require(
            after == dict(row, Status=0, Duration=0, ApplicationId=row["ApplicationId"] & 65535, Checksum=0)
            and len(trail) == len(logs) + 1
            and set(logs).issubset(trail)
        )
    return "removed"


async def transition(service, rec, c, n, code, actor, stage, previous, apply_manual=False):
    e = rec.effect
    require(rec.request_id < 0 and e["kind"] == "external")
    cards = await catalog(service.db, rec.site_id)
    if stage == "rejected":
        return stage
    if apply_manual:
        require(stage == "approved" and previous in ("hr", "execution") and e["origin"] == "manual")
        result = await asyncio.to_thread(s._run_kara_writeback_sync, c, n, finish_manual, code, e, cards, actor)
        rec.effect = dict(e, manual_result=result)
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
