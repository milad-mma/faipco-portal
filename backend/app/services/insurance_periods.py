"""Policy dates use Tehran civil time. A policy end and a public close are inclusive."""

import re
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import jdatetime
from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from app.core import insurance_rules as rules
from app.models.employee import Employee
from app.models.insurance import (
    InsuranceContract as Contract,
    InsuranceActivity as Activity,
    InsuranceRegistration as Registration,
    InsuranceRegistrationGrant as Grant,
    InsuranceMember,
)
from app.models.notice import Notice, NoticePriority, NoticeStatus, NoticeTarget, NoticeTargetType, NoticeType
from app.models.site import Site
from app.models.user import User
from app.services.push_dispatch import enqueue_notice_push

TZ = ZoneInfo("Asia/Tehran")
REASONS = ("ازدواج", "تولد فرزند", "حذف عضو", "تغییر تکفل", "اصلاح مشخصات", "اطلاعات بانکی", "سایر")
VISIBLE = ("request", "registered", "edited", "declined", "coverage", "withdrawn", "rejected_doc")


def today():
    return datetime.now(TZ).date()


def parse(value):
    try:
        y, m, d = map(int, value.replace("-", "/").split("/"))
        if not 1200 <= y <= 1700:
            raise ValueError
        return jdatetime.date(y, m, d).togregorian()
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise HTTPException(422, "تاریخ شمسی معتبر وارد کنید.")


def jalali(day):
    j = jdatetime.date.fromgregorian(date=day)
    return f"{j.year:04}/{j.month:02}/{j.day:02}"


def midnight_after(day):
    return datetime.combine(day + timedelta(days=1), time.min, TZ)


def eligible_on(hire, cfg):
    try:
        start = parse(
            rules.format_jalali_compact(str(hire))
            if hire and len(str(hire)) == 8 and str(hire).isdigit()
            else hire
        )
    except HTTPException:
        return None
    if cfg["unit"] == "days":
        return start + timedelta(days=cfg["wait"])
    j = jdatetime.date.fromgregorian(date=start)
    y, month = divmod(j.year * 12 + j.month - 1 + cfg["wait"], 12)
    first = jdatetime.date(y, month + 1, 1)
    length = 31 if month < 6 else 30 if month < 11 or first.isleap() else 29
    return jdatetime.date(y, month + 1, min(j.day, length)).togregorian()


def undated(c):
    """Only the original, not-yet-configured import has no period dates."""
    return c.id == 1 and not c.config.get("start")


def applies(c, site):
    return undated(c) or site in c.config["sites"]


def closed(c, contracts, site, day):
    if undated(c):
        return any(not undated(o) and applies(o, site) and parse(o.config["opens"]) <= day for o in contracts)
    return day > parse(c.config["end"])


def public_end(c, emp, day):
    cfg = c.config
    if undated(c) or not (parse(cfg["opens"]) <= day <= parse(cfg["closes"])):
        return None
    due = eligible_on(emp.hire_date_jalali, cfg)
    return midnight_after(parse(cfg["closes"])) if due and due <= day else None


def legacy_registration():
    return select(Registration.id).where(Registration.contract_id == 1, Registration.insurance_no != "").exists()


def policy_query():
    # Earlier builds of 168 seeded ID 1 unconditionally. Keep any associated history intact.
    return select(Contract).where(
        (Contract.id != 1)
        | Contract.config["start"].as_string().is_not(None)
        | legacy_registration()
        | select(Grant.id).where(Grant.contract_id == 1).exists()
        | select(Activity.id).where(Activity.contract_id == 1).exists()
    )


async def contracts(db):
    return list(await db.scalars(policy_query().order_by(Contract.id.desc())))


async def lock_employee(db, employee_id):
    await db.execute(select(Employee.id).where(Employee.id == employee_id).with_for_update())


async def get_policy(db, cid, site, *, writable=False):
    all_rows = await contracts(db)
    c = next((o for o in all_rows if o.id == cid and applies(o, site)), None)
    if not c:
        raise HTTPException(404, "قرارداد برای این سایت یافت نشد.")
    if writable and closed(c, all_rows, site, today()):
        raise HTTPException(409, "این دوره آرشیو شده است.")
    return c


async def update_legacy(db, payload, user):
    if payload.unit == "months" and payload.wait > 240:
        raise HTTPException(422, "حداقل سابقه نمی‌تواند بیشتر از ۲۴۰ ماه باشد.")
    c = await db.scalar(policy_query().where(Contract.id == 1).with_for_update())
    if not c:
        raise HTTPException(404, "قرارداد اولیه یافت نشد.")
    if not undated(c):
        raise HTTPException(409, "این قرارداد تاریخ دارد. از فرم کامل ویرایش قرارداد استفاده کنید.")
    sites = set(await db.scalars(select(Site.id).where(Site.is_active.is_(True))))
    policies = await contracts(db)
    if not sites or all(closed(c, policies, sid, today()) for sid in sites):
        raise HTTPException(409, "قرارداد اولیه آرشیو شده است.")
    c.title = payload.title
    c.config = {**c.config, **payload.model_dump(exclude={"title"}), "manager": user.id}
    await db.commit()
    return {"id": 1}


async def validate_policy_edit(db, policy, sites, start, end):
    # Do not hide records when the scope changes, or truncate a granted deadline.
    if undated(policy) or set(policy.config["sites"]) - sites:
        references = [
            select(model.employee_id).where(model.contract_id == policy.id)
            for model in (Registration, Grant, Activity)
        ]
        referenced = references[0].union_all(*references[1:])
        where = Employee.site_id.not_in(sites)
        if not undated(policy):
            where = Employee.site_id.in_(set(policy.config["sites"]) - sites)
        if await db.scalar(select(Employee.id).where(Employee.id.in_(referenced), where).limit(1)):
            raise HTTPException(409, "سایت دارای سابقه ثبت‌نام، مهلت یا رویداد را در قرارداد نگه دارید.")
    if await db.scalar(select(Grant.id).where(
        Grant.contract_id == policy.id, Grant.revoked_at.is_(None),
        Grant.ends_at > datetime.now(timezone.utc), Grant.ends_at > midnight_after(end),
    ).limit(1)):
        raise HTTPException(409, "پایان قرارداد پیش از پایان یک مهلت اختصاصی است.")
    if await db.scalar(select(Registration.id).where(
        Registration.contract_id == policy.id,
        (Registration.coverage_start < jalali(start)) | (Registration.coverage_start > jalali(end)),
    ).limit(1)):
        raise HTTPException(409, "تاریخ پوشش ثبت‌شده خارج از بازه پیشنهادی است.")


async def create_policy(service, payload, allowed, user, cid=None):
    db = service.db
    cfg = payload.model_dump(exclude={"title"})
    if not payload.title.strip() or not payload.insurer.strip():
        raise HTTPException(422, "عنوان و بیمه‌گر را وارد کنید.")
    # Serialize edits, including moves between disjoint sets of sites.
    existing = None
    if cid is not None:
        existing = await db.scalar(policy_query().where(Contract.id == cid).with_for_update())
        if not existing:
            raise HTTPException(404, "قرارداد یافت نشد.")
        if allowed is not None and (undated(existing) or not set(existing.config["sites"]) <= allowed):
            raise HTTPException(403, "ویرایش به مجوز مدیریت همه سایت‌های این قرارداد نیاز دارد.")
    sites = set(payload.sites)
    if allowed is not None and not sites <= allowed:
        raise HTTPException(403, "سایت غیرمجاز است.")
    ids = set(
        await db.scalars(
            select(Site.id).where(Site.is_active.is_(True), Site.id.in_(sites)).order_by(Site.id).with_for_update()
        )
    )
    if ids != sites:
        raise HTTPException(422, "سایت انتخاب‌شده فعال نیست.")
    for k in ("start", "end", "opens", "closes"):
        cfg[k] = jalali(parse(cfg[k]))
    start, end, opens, finish = [parse(cfg[k]) for k in ("start", "end", "opens", "closes")]
    if not (start <= end and opens <= finish <= end and (existing is not None or end >= today())):
        raise HTTPException(422, "بازهٔ قرارداد و ثبت‌نام را بررسی کنید.")
    if payload.unit == "months" and payload.wait > 240:
        raise HTTPException(422, "سابقهٔ ماهانه بیش از حد مجاز است.")
    table = service._sanitize_rate_table(payload.rate_table)
    if (
        not table
        or len(table["rows"]) != len(payload.rate_table.get("rows", []))
        or any(
            not str(row.get(field, "")).isdecimal() or int(row[field]) > 10**15
            for row in payload.rate_table["rows"]
            for field in ("dependent", "non_dependent")
        )
    ):
        raise HTTPException(422, "جدول حق بیمه معتبر نیست.")
    if len(payload.notes) > 30 or any(len(note) > 500 for note in payload.notes):
        raise HTTPException(422, "تا ۳۰ نکته و هر نکته حداکثر ۵۰۰ نویسه مجاز است.")
    for row in table["rows"]:
        if row.get("age_from", 0) > row.get("age_to", 150):
            raise HTTPException(422, "بازهٔ سن معتبر نیست.")
    cfg.update(
        sites=sorted(ids), rate_table=table, notes=service._sanitize_notes(payload.notes) or [], manager=user.id
    )
    policies = await contracts(db)
    for c in policies:
        if c.id == cid or undated(c):
            continue
        old = c.config
        if sites.intersection(old["sites"]) and (
            start <= parse(old["end"])
            and end >= parse(old["start"])
            or opens <= parse(old["closes"])
            and finish >= parse(old["opens"])
        ):
            raise HTTPException(409, "بازهٔ قرارداد یا مهلت عمومی با دورهٔ دیگری در همین سایت تداخل دارد.")
    if existing is not None:
        await validate_policy_edit(db, existing, sites, start, end)
    row = existing or Contract()
    row.title, row.config = payload.title.strip(), cfg
    db.add(row)
    await db.commit()
    return {"id": row.id}


async def notify(db, employees, title, body, sender=None):
    if not employees:
        return
    if not sender:
        sender = await db.scalar(select(User.id).where(User.is_superuser.is_(True)).order_by(User.id).limit(1))
    if not sender:
        raise HTTPException(409, "فرستندهٔ اطلاعیه تنظیم نشده است.")
    n = Notice(
        sender_id=sender,
        title=title,
        body=body,
        priority=NoticePriority.high,
        status=NoticeStatus.published,
        notice_type=NoticeType.normal,
        publish_at=datetime.now(timezone.utc),
    )
    db.add(n)
    await db.flush()
    db.add_all(
        [NoticeTarget(notice_id=n.id, target_type=NoticeTargetType.employee, target_id=i) for i in set(employees)]
    )
    await db.flush()
    await enqueue_notice_push(db, n)


async def inform_hr(service, emp, c, event):
    from app.services.push_dispatch import enqueue_event_push, business_event_key

    recipients = await service._left_recipients(emp.site_id)
    if recipients:
        text = f"{event.data['title']} · {emp.first_name} {emp.last_name} · {c.title}"
        await enqueue_event_push(
            service.db,
            recipients,
            f"/insurance/admin?period={c.id}&tab=changes",
            text,
            "high",
            event_key=business_event_key("insurance", emp.site_id, event.id, "change"),
        )


async def record(db, cid, eid, kind, title, state="new", marker=None, **details):
    row = Activity(
        contract_id=cid,
        employee_id=eid,
        kind=kind,
        state=state,
        marker=marker,
        data={"title": title, **details},
        created_at=datetime.now(timezone.utc),
    )
    db.add(row)
    await db.flush()
    return row


def snapshot(r):
    if not r or not r.insurance_no:
        return {}
    fields = {
        "نام": "first_name",
        "نام خانوادگی": "last_name",
        "نام پدر": "father_name",
        "تولد": "birth_date",
        "کد ملی": "national_id",
        "شناسنامه": "birth_certificate_no",
        "موبایل": "mobile_number",
    }

    def identity(person):
        out = {k: getattr(person, v) for k, v in fields.items()}
        out["جنسیت"] = "مرد" if person.gender == 1 else "زن"
        out["تأهل"] = "مجرد" if person.marital_status == rules.MARITAL_SINGLE else "متأهل"
        return out

    out = identity(r)
    out.update(
        {
            "شماره بیمه": r.insurance_no,
            "بانک": rules.BANK_CODES.get(r.bank_code, str(r.bank_code)),
            "حساب": r.account_number,
            "شبا": r.sheba,
            "نوع حساب": rules.ACCOUNT_TYPES.get(r.account_type),
            "صاحب حساب": r.account_owner,
            "کد ملی صاحب حساب": r.account_owner_national_id,
        }
    )
    out["تاریخ استخدام"] = r.employment_date
    for member in r.members:
        if member.member_type == "pending":
            continue
        key = rules.MEMBER_TYPES[member.member_type]["title"] + " " + member.national_id
        detail = identity(member)
        detail["تکفل"] = (
            "تحت تکفل"
            if rules.member_is_dependent(member.member_type, member.kafala_status, member.dependency_code)
            else "غیر تحت تکفل"
        )
        detail["مدرک"] = f"{member.document.file_name} (#{member.document.id})" if member.document else "ندارد"
        out.update({f"{key} · {k}": v for k, v in detail.items()})
    return out


def differences(before, after):
    return [
        [k, before.get(k), after.get(k)] for k in dict.fromkeys([*before, *after]) if before.get(k) != after.get(k)
    ]


async def previous(db, c, employee_id):
    if undated(c):
        return None
    candidates = await contracts(db)
    ids = [v.id for v in candidates if undated(v) or parse(v.config["end"]) < parse(c.config["start"])]
    if not ids:
        return None
    from sqlalchemy import case

    rank = {v.id: (parse(v.config["end"]).toordinal() if not undated(v) else 0) for v in candidates if v.id in ids}
    return await db.scalar(
        select(Registration)
        .where(
            Registration.contract_id.in_(ids),
            Registration.employee_id == employee_id,
            Registration.insurance_no != "",
            Registration.withdrawn_at.is_(None),
        )
        .options(selectinload(Registration.members).selectinload(InsuranceMember.document))
        .order_by(case(rank, value=Registration.contract_id).desc())
        .limit(1)
    )


async def windows(service, emp):
    db = service.db
    day = today()
    now = datetime.now(timezone.utc)
    rows = [c for c in await contracts(db) if applies(c, emp.site_id)]
    if not rows:
        return []
    grants = dict(
        (
            await db.execute(
                select(Grant.contract_id, func.max(Grant.ends_at))
                .where(
                    Grant.employee_id == emp.id,
                    Grant.starts_at <= now,
                    Grant.ends_at > now,
                    Grant.revoked_at.is_(None),
                )
                .group_by(Grant.contract_id)
            )
        ).all()
    )
    result = []
    for c in rows:
        archived = closed(c, rows, emp.site_id, day)
        public = None if archived else public_end(c, emp, day)
        private = grants.get(c.id)
        if private and not private.tzinfo:
            private = private.replace(tzinfo=timezone.utc)
        deadline = max(filter(None, (public, private)), default=None)
        legacy = False
        if undated(c) and not archived and not c.config.get("private_only"):
            if c.config.get("hire_enabled"):
                # Preserve edit access. First enrollment requires a dated grant.
                registered = await db.scalar(select(Registration.id).where(
                    Registration.contract_id == 1, Registration.employee_id == emp.id,
                    Registration.insurance_no != "", Registration.withdrawn_at.is_(None),
                ))
                legacy = bool(registered) and await service.is_site_enabled(emp.site_id)
            elif await db.scalar(select(legacy_registration())):
                legacy = await service.is_site_enabled(emp.site_id)
            elif not private:
                continue
        enabled = not archived and bool(legacy or deadline) and emp.is_active and emp.is_enabled
        result.append(
            (
                c,
                dict(
                    id=c.id,
                    title=c.title,
                    archived=archived,
                    enabled=enabled,
                    deadline=None if archived or legacy else deadline,
                    start=c.config.get("start"),
                    end=c.config.get("end"),
                ),
            )
        )
    return result


async def personal(service, emp):
    rows = await windows(service, emp)
    selected = (
        [(c, info) for c, info in rows if c.id == service.cid]
        if service.cid
        else sorted(
            rows,
            key=lambda pair: (
                pair[1]["enabled"],
                not pair[1]["archived"] and (undated(pair[0]) or parse(pair[0].config["start"]) <= today()),
                pair[1]["start"] or "",
            ),
            reverse=True,
        )
    )
    if not selected and service.cid is None:
        return None, None, None, None
    if not selected:
        raise HTTPException(404, "دوره یافت نشد.")
    c, info = selected[0]
    service.cid = c.id
    reg = await service.get_registration(emp.id)
    if reg and reg.withdrawn_at:
        info = {**info, "withdrawn": True, "enabled": False, "deadline": None}
    last = await service.db.scalar(
        select(Activity)
        .where(
            Activity.employee_id == emp.id,
            Activity.contract_id == c.id,
            Activity.kind.in_(("request", "declined", "registered", "edited")),
        )
        .order_by(Activity.id.desc())
        .limit(1)
    )
    pending = last and last.kind == "request" and last.state == "pending"
    complete = reg and reg.insurance_no
    previous_reg = await previous(service.db, c, emp.id) if not complete and info["enabled"] else None
    info = {
        **info,
        "choices": [i for _, i in rows],
        "reasons": REASONS,
        "declined": bool(last and last.kind == "declined" and not complete),
        "can_request": bool(
            complete and not reg.withdrawn_at and not info["archived"] and not info["enabled"] and not pending
        ),
        "request": dict(state=last.state, **last.data) if last and last.kind == "request" else None,
    }
    return c, info, reg, previous_reg


async def employee_action(service, emp, payload):
    db = service.db
    await lock_employee(db, emp.id)
    c, info, reg, _ = await personal(service, emp)
    if c is None:
        raise HTTPException(404, "دوره یافت نشد.")
    if payload.action == "decline" and info["enabled"] and not (reg and reg.insurance_no) and not info["declined"]:
        await record(db, c.id, emp.id, "declined", "عدم تمایل به ثبت‌نام", state="done")
    elif (
        payload.action == "request" and info["can_request"] and payload.reason in REASONS and payload.note.strip()
    ):
        event = await record(
            db,
            c.id,
            emp.id,
            "request",
            "درخواست تغییرات",
            state="pending",
            reason=payload.reason,
            note=payload.note.strip(),
            registration_id=reg.id,
        )
        await inform_hr(service, emp, c, event)
    else:
        raise HTTPException(409, "شرایط درخواست یا توضیحات را بررسی کنید.")
    await db.commit()
    return {"ok": True}


CHANGE_DEFAULTS = {
    "change_approved_title": "نتیجه درخواست تغییرات بیمه",
    "change_approved_body": "{قرارداد} · ویرایش ثبت‌نام تا {مهلت ویرایش} مجاز است. از بخش بیمه تکمیلی اقدام کنید. {پاسخ منابع انسانی}",
    "change_rejected_title": "نتیجه درخواست تغییرات بیمه",
    "change_rejected_body": "{قرارداد} · درخواست تغییرات شما رد شد. {پاسخ منابع انسانی}",
}


def decision_message(settings, approved, emp, contract, reason, response, end):
    prefix = "change_approved" if approved else "change_rejected"
    values = {
        "نام پرسنل": f"{emp.first_name} {emp.last_name}".strip(),
        "قرارداد": contract.title,
        "نوع درخواست": reason,
        "پاسخ منابع انسانی": response.strip(),
        "مهلت ویرایش": deadline_text(end) if approved else "",
    }

    def render(key):
        # Substitute once, so braces inside HR's response stay literal.
        template = settings.get(key) or CHANGE_DEFAULTS[key]
        result = re.sub(r"\{([^{}]+)\}", lambda m: values.get(m[1], m[0]), template).strip()
        if not result:
            result = re.sub(r"\{([^{}]+)\}", lambda m: values.get(m[1], m[0]), CHANGE_DEFAULTS[key]).strip()
        return result

    return render(prefix + "_title")[:255], render(prefix + "_body")


async def decide(db, event_id, payload, sites, user):
    event = await db.scalar(select(Activity).where(Activity.id == event_id).with_for_update())
    if not event or event.kind not in VISIBLE:
        raise HTTPException(404, "درخواست یافت نشد.")
    emp = await db.get(Employee, event.employee_id)
    if sites is not None and emp.site_id not in sites:
        raise HTTPException(403, "سایت غیرمجاز است.")
    c = await get_policy(db, event.contract_id, emp.site_id)
    now = datetime.now(timezone.utc)
    if event.kind == "request" and event.state == "pending" and payload.action in ("approve", "reject"):
        approved = payload.action == "approve"
        event.state = "approved" if approved else "rejected"
        end = None
        if approved:
            valid = await db.scalar(
                select(Registration.id).where(
                    Registration.id == event.data["registration_id"], Registration.withdrawn_at.is_(None)
                )
            )
            if not valid or not emp.is_active or not emp.is_enabled:
                raise HTTPException(409, "پرسنل یا ثبت‌نام فعال نیست.")
            await get_policy(db, c.id, emp.site_id, writable=True)
            end = now + timedelta(days=payload.days)
            if not undated(c):
                end = min(end, midnight_after(parse(c.config["end"])))
            grant = Grant(
                contract_id=c.id,
                employee_id=emp.id,
                starts_at=now,
                ends_at=end,
                created_by_user_id=user.id,
                note=event.data["reason"],
            )
            db.add(grant)
            await db.flush()
            await record(db, c.id, emp.id, "notice", "مهلت ویرایش", "done", f"grant:{grant.id}")
            event.data = {**event.data, "until": end.isoformat()}
        from app.services.insurance_service import InsuranceService

        settings = await InsuranceService(db).get_settings()
        title, body = decision_message(settings, approved, emp, c, event.data["reason"], payload.note, end)
        await notify(db, [emp.id], title, body, user.id)
    elif event.kind != "request" and payload.action in ("reviewed", "sent", "applied"):
        event.state = payload.action
    else:
        raise HTTPException(409, "این درخواست قبلاً بررسی شده یا عملیات مجاز نیست.")
    event.data = {**event.data, "response": payload.note, "by": user.id, "at": now.isoformat()}
    await db.commit()
    return {"ok": True}


def deadline_text(end):
    local = end.astimezone(TZ)
    if local.time() == time.min:
        local -= timedelta(minutes=1)
    return f"{jalali(local.date())} ساعت {local:%H:%M}"


async def grant_notice(db, grant, c, eid, sender):
    await notify(
        db,
        [eid],
        "مهلت اختصاصی بیمه تکمیلی",
        f"{c.title} · برای ثبت‌نام یا ویرایش تا {deadline_text(grant.ends_at)} به بخش بیمه تکمیلی مراجعه کنید.",
        sender,
    )
    await record(db, c.id, eid, "notice", "مهلت اختصاصی", "done", f"grant:{grant.id}")


async def process_windows(db):
    """Batch recipients by policy/deadline. Advisory lock + durable keys prevent duplicate jobs."""
    if db.get_bind().dialect.name == "postgresql" and not await db.scalar(
        select(func.pg_try_advisory_xact_lock(16801405))
    ):
        return
    day, now = today(), datetime.now(timezone.utc)
    policies = await contracts(db)
    for c in policies:
        cfg = c.config
        if not undated(c) and (day > parse(cfg["end"]) or day < parse(cfg["opens"])):
            continue
        active = (
            (
                await db.execute(
                    select(Grant)
                    .where(
                        Grant.contract_id == c.id,
                        Grant.revoked_at.is_(None),
                        Grant.starts_at <= now,
                        Grant.ends_at > now,
                    )
                    .order_by(Grant.ends_at)
                )
            )
            .scalars()
            .all()
        )
        grants = {g.employee_id: g for g in active}
        legacy_hires = undated(c) and cfg.get("hire_enabled")
        if undated(c) and not grants and not legacy_hires:
            continue
        if legacy_hires:
            scope = Employee.site_id.in_(select(Site.id).where(Site.is_active.is_(True)))
        elif undated(c):
            scope = Employee.id.in_(list(grants))
        else:
            scope = Employee.site_id.in_(cfg["sites"])
        stmt = select(Employee.id, Employee.site_id, Employee.hire_date_jalali).where(
            Employee.is_active.is_(True), Employee.is_enabled.is_(True), scope
        )
        people = (await db.execute(stmt)).all()
        done = set(
            await db.scalars(
                select(Registration.employee_id).where(
                    Registration.contract_id == c.id, Registration.insurance_no != ""
                )
            )
        )
        done.update(
            await db.scalars(
                select(Activity.employee_id).where(Activity.contract_id == c.id, Activity.kind == "declined")
            )
        )
        sent = dict(
            (
                await db.execute(
                    select(Activity.marker, Activity.created_at).where(
                        Activity.contract_id == c.id, Activity.marker.is_not(None)
                    )
                )
            ).all()
        )
        batches = {}
        for emp in people:
            if closed(c, policies, emp.site_id, day):
                continue
            g = grants.get(emp.id)
            auto = False
            if g:
                end = g.ends_at
                if not end.tzinfo:
                    end = end.replace(tzinfo=timezone.utc)
                key = f"grant:{g.id}"
                if g.note == "استخدام خودکار" and (undated(c) or f"hire:1:{emp.id}" in sent):
                    if emp.id in done:
                        continue
                    key = f"hire:1:{emp.id}"
                elif not undated(c) and g.note == "استخدام خودکار":
                    due = eligible_on(emp.hire_date_jalali, cfg)
                    if emp.id in done or not due:
                        continue
                    key = f"hire:{c.id}:{emp.id}:{due.isoformat()}"
            elif emp.id in done:
                continue
            elif legacy_hires:
                # One window per employee, even if HR changes the waiting period later.
                key = f"hire:1:{emp.id}"
                if key in sent:
                    continue
                due = eligible_on(emp.hire_date_jalali, cfg)
                if not due or not due <= day < due + timedelta(days=cfg["days"]):
                    continue
                end = midnight_after(due + timedelta(days=cfg["days"] - 1)).astimezone(timezone.utc)
                auto = True
            else:
                end = public_end(c, emp, day)
                key = f"public:{c.id}:{emp.id}"
                if not undated(c) and cfg.get("hire_enabled", True):
                    due = eligible_on(emp.hire_date_jalali, cfg)
                    if (due and parse(cfg["opens"]) < due <= day
                            and f"hire:{c.id}:{emp.id}" not in sent):
                        # When eligibility is reached just before the public deadline, retain the
                        # longer of that deadline and the employee's own enrollment window.
                        first = due if due <= parse(cfg["closes"]) else max(due, parse(cfg["start"]))
                        personal_end = midnight_after(
                            min(parse(cfg["end"]), first + timedelta(days=cfg["days"] - 1))
                        )
                        if first <= day and personal_end > now and (not end or personal_end > end):
                            key = f"hire:{c.id}:{emp.id}:{due.isoformat()}"
                            if key in sent:
                                continue
                            end, auto = personal_end, True
            if not end:
                continue
            if auto:
                db.add(
                    Grant(
                        employee_id=emp.id,
                        contract_id=c.id,
                        starts_at=now,
                        ends_at=end,
                        note="استخدام خودکار",
                        created_by_user_id=cfg["manager"],
                    )
                )
            if key in sent:
                first_notice = sent[key].replace(tzinfo=sent[key].tzinfo or timezone.utc)
                if end - now > timedelta(hours=24) or emp.id in done or now - first_notice < timedelta(hours=1):
                    continue
                key += ":reminder"
                if key in sent:
                    continue
            db.add(
                Activity(employee_id=emp.id, contract_id=c.id, kind="notice", state="done", marker=key, data={})
            )
            title = (
                "یادآوری پایان مهلت بیمه تکمیلی"
                if key.endswith(":reminder")
                else "فرصت ثبت‌نام بیمه تکمیلی ویژه همکاران جدید" if auto else "مهلت ثبت‌نام و ویرایش بیمه تکمیلی"
            )
            batches.setdefault((title, deadline_text(end)), []).append(emp.id)
        for (title, end), ids in batches.items():
            await notify(
                db,
                ids,
                title,
                f"{c.title} · تا {end} برای ثبت‌نام یا ویرایش به بخش بیمه تکمیلی پرتال مراجعه کنید. ثبت‌نام اختیاری است.",
                cfg.get("manager"),
            )
    await db.commit()
