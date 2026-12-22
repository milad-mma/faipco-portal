"""Personnel certificates. Only the server chooses the subject and workflow."""

from datetime import datetime, timezone
from typing import Annotated, Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field, ConfigDict
from app.core.deps import get_current_user
from app.core.persian_date import get_current_jalali_date
from app.core.site_access import get_sites_with_permission
from app.db.session import get_db
from app.models.employee import Employee as E, Department
from app.models.site import Site
from app.models.user import User
from app.models.family import FamilyProfile
from app.models.certificate import Policy, Certificate as C
from app.services.loan_service import LoanService
from app.services.access_gate_service import (
    AccessGateBlocked,
    AccessGateService,
    FEATURE_CERTIFICATE_REQUEST,
)
from app.services.push_dispatch import business_event_key, enqueue_event_push

router = APIRouter()
DB = Annotated[AsyncSession, Depends(get_db)]
Actor = Annotated[User, Depends(get_current_user)]
Mode = Literal["off", "optional", "required"]
from app.services.certificate_messages import (
    DEFAULTS,
    templates,
    render,
    publish_result,
    normalized,
)
import re, hashlib, json
from uuid import UUID
from app.models.notice import Notice
from sqlalchemy import update


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Settings(Input):
    request_title: str = Field(
        default="گواهی اشتغال به کار و کسر از حقوق",
        min_length=1,
        max_length=120,
        pattern=r"^[^\r\n]+$",
    )
    request_guide: str = Field(
        default="پس از اعلام آمادگی، گواهی را حضوری از منابع انسانی محل کارتان دریافت کنید.",
        min_length=1,
        max_length=1000,
    )
    enabled: bool = False
    steps: list[Literal["unit", "hr", "manager", "hq"]] = [
        "unit",
        "hr",
        "manager",
        "hq",
    ]
    hr: list[int] = []
    manager: int | None = None
    destination: int | None = None
    employment: Mode = "off"
    deduction: Mode = "off"
    numbering: Literal["auto", "manual"] = "auto"
    messages: dict[str, str] = DEFAULTS


class Form(Input):
    kind: Literal["employment", "deduction"]
    father: str = Field(default="", max_length=100)
    recipient: str = Field(min_length=1, max_length=180)
    reason: str = Field(min_length=1, max_length=1500)
    branch: str = Field(default="", max_length=30)
    guarantee: bool = False
    borrower: str = Field(default="", max_length=150)


class Action(Input):
    version: int
    action: Literal[
        "approve",
        "reject",
        "refer",
        "issue",
        "deliver",
        "active",
        "settled",
        "void",
        "transfer",
        "return",
        "resubmit",
        "withdraw",
        "request_void",
        "approve_void",
        "deny_void",
        "receive",
        "redirect",
    ]
    note: str = Field(default="", max_length=1000)
    old: int | None = None
    new: int | None = None
    form: Form | None = None


def require(test, detail="دسترسی ندارید.", code=403):
    if not test:
        raise HTTPException(code, detail)


def valid(condition, message):
    require(condition, message, 400)


async def scope(db, u, key, site):
    allowed = await get_sites_with_permission(db, u, "certificates." + key)
    return allowed is None or site in allowed


async def policy(db, sid):
    row = await db.get(Policy, sid)
    p = Settings(**row.policy) if row else Settings()
    p.messages = normalized(p.messages)
    return p


async def employee(db, u, eid=None):
    eid = eid or u.employee_id
    e = await db.get(E, eid) if eid else None
    require(e and e.is_active and e.is_enabled, "پرسنل فعال پیدا نشد.", 404)
    if eid != u.employee_id:
        require(await scope(db, u, "manage", e.site_id))
    return e


async def identity(db, e):
    profile = await db.scalar(
        select(FamilyProfile).where(FamilyProfile.employee_id == e.id)
    )
    father = ""
    if profile:
        father = (
            (profile.approved_data or {}).get("employee_father_name")
            or (
                profile.employee_father_name
                if profile.status not in ("returned", "rejected")
                else ""
            )
            or ""
        ).strip()
    return dict(
        name=f"{e.first_name} {e.last_name}",
        code=e.personnel_code,
        national=e.national_code,
        hire=e.hire_date_jalali,
        father=father,
        unit=await db.scalar(
            select(Department.name).where(Department.id == e.department_id)
        ),
    )


def details(person, f):
    data = f.model_dump()
    father = person["father"] or f.father
    valid(any(c.isalpha() for c in father), "نام پدر پرسنل را وارد کنید.")
    if f.kind == "employment":
        data.update(branch="", guarantee=False)
    if not data["guarantee"]:
        data["borrower"] = ""
    else:
        valid(f.borrower, "نام وام‌گیرنده را وارد کنید.")
    return {**data, **person, "father": father}


async def available(db, ids, sid=None):
    q = (
        select(E.id)
        .join(User, User.employee_id == E.id)
        .where(E.id.in_(ids), E.is_active, E.is_enabled, User.is_active)
    )
    if sid:
        q = q.where(E.site_id == sid)
    return sorted(set(await db.scalars(q)))


@router.get("/sites")
async def sites(db: DB, u: Actor):
    rights = {
        k: await get_sites_with_permission(db, u, "certificates." + k)
        for k in ("settings", "manage")
    }
    return [
        dict(
            id=s.id,
            name=s.name,
            **{k: v is None or s.id in v for k, v in rights.items()},
        )
        for s in await db.scalars(select(Site).where(Site.is_active))
    ]


@router.get("/settings/{sid}")
async def settings(sid: int, db: DB, u: Actor):
    require(await scope(db, u, "settings", sid))
    return await policy(db, sid)


@router.put("/settings/{sid}")
async def save(sid: int, p: Settings, db: DB, u: Actor):
    require(await scope(db, u, "settings", sid))
    valid(await db.get(Site, sid), "سایت نامعتبر است.")
    valid(len(set(p.steps)) == len(p.steps), "مرحله تکراری است.")
    valid(not p.enabled or p.hr, "مسئول صدور منابع انسانی انتخاب شود.")
    valid(
        not p.enabled or "manager" not in p.steps or p.manager, "مدیر سایت انتخاب شود."
    )
    ids = set(p.hr + ([p.manager] if p.manager else []))
    valid(
        set(await available(db, ids, sid)) == ids,
        "مسئولان باید فعال و دارای حساب در همین سایت باشند.",
    )
    if {p.employment, p.deduction} != {"off"}:
        valid(
            p.destination and p.destination != sid and "hq" in p.steps,
            "سایت مقصد و مرحله دفتر مرکزی را انتخاب کنید.",
        )
        dest = await policy(db, p.destination)
        if p.enabled and "required" in (p.employment, p.deduction):
            valid(
                dest.enabled and await available(db, dest.hr, p.destination),
                "برای ارجاع اجباری مسئول فعال دفتر مرکزی لازم است.",
            )
    row = await locked_policy(db, sid)
    p.messages = normalized(row.policy.get("messages", {}))
    # Older clients saving workflow settings do not send the card fields.
    for field in ("request_title", "request_guide"):
        if field not in p.model_fields_set and field in row.policy:
            setattr(p, field, row.policy[field])
    row.policy = p.model_dump()
    await db.commit()
    return p


async def locked_policy(db, sid):
    from sqlalchemy.dialects.postgresql import insert

    await db.execute(
        insert(Policy)
        .values(site_id=sid, policy=Settings().model_dump())
        .on_conflict_do_nothing(index_elements=["site_id"])
    )
    return await db.scalar(
        select(Policy)
        .where(Policy.site_id == sid)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


@router.get("/settings/{sid}/notification-templates")
async def read_messages(sid: int, db: DB, u: Actor):
    require(await scope(db, u, "settings", sid))
    return templates((await policy(db, sid)).messages)


@router.put("/settings/{sid}/notification-templates")
async def save_messages(sid: int, texts: dict[str, str], db: DB, u: Actor):
    require(await scope(db, u, "settings", sid))
    valid(await db.get(Site, sid), "سایت نامعتبر است.")
    row = await locked_policy(db, sid)
    messages = normalized(row.policy.get("messages", {}))
    valid(set(texts) <= set(DEFAULTS), "قالب نامعتبر است.")
    for t in templates(messages):
        k = t["key"]
        if k not in texts:
            continue
        value = texts[k].strip() or t["default"]
        valid(len(value) <= t["max_length"], "متن طولانی است.")
        rest = re.sub(r"\{(\w+)\}", lambda m: "" if m[1] in t["vars"] else m[0], value)
        valid("{" not in rest and "}" not in rest, "متغیر نامعتبر در " + t["label"])
        messages[k] = value
    row.policy = {**row.policy, "messages": messages}
    await db.commit()
    return templates(messages)


@router.get("/people/{sid}")
async def people(sid: int, db: DB, u: Actor):
    require(await scope(db, u, "settings", sid) or await scope(db, u, "manage", sid))
    linked = select(User.id).where(User.employee_id == E.id, User.is_active).exists()
    result = await db.execute(
        select(E.id, E.first_name, E.last_name, E.personnel_code, linked)
        .where(E.site_id == sid, E.is_active, E.is_enabled)
        .order_by(E.last_name)
    )
    return [
        dict(id=eid, label=f"{first} {last} · {code}", assignable=active)
        for eid, first, last, code, active in result
    ]


@router.get("/profile")
async def profile(db: DB, u: Actor, eid: int | None = None):
    e = await employee(db, u, eid)
    site_policy = await policy(db, e.site_id)
    return dict(
        **await identity(db, e),
        enabled=site_policy.enabled,
        request_title=site_policy.request_title,
        request_guide=site_policy.request_guide,
    )


def inbox_condition(eid):
    home = select(E.site_id).where(E.id == eid).scalar_subquery()
    role = C.route[0]["key"].astext
    expected = C.route[0]["site"].as_integer()
    return C.actors.contains([eid]) & or_(
        role.in_(["receive", "delivery", "voidReview", "issue", "hr", "manager"])
        & (C.site_id == home),
        role.notin_(["receive", "delivery", "voidReview", "issue", "hr", "manager"])
        & or_(expected.is_(None), expected == home),
    )


@router.get("/count")
async def count(db: DB, u: Actor, summary: bool = False):
    if not u.employee_id:
        return dict(count=0, history=False)
    inbox = inbox_condition(u.employee_id)
    history = C.history.contains([{"user": u.id, "decision": True}])
    total = await db.scalar(select(func.count()).select_from(C).where(inbox))
    if summary:
        return dict(count=total, history=False)
    acted = bool(await db.scalar(select(C.id).where(history).limit(1)))
    capable = bool(total or acted)
    if not capable:
        e = await db.get(E, u.employee_id)
        if e:
            p = await policy(db, e.site_id)
            if p.enabled:
                capable = e.id in p.hr or ("manager" in p.steps and p.manager == e.id)
                if not capable and "unit" in p.steps:
                    from app.services.my_staff_service import is_supervisor

                    capable = await is_supervisor(db, e)
    return dict(count=total, history=acted, can_approve=capable)


async def local_staff(db, p, eid, sid):
    staff = await available(db, set(p.hr), sid)
    others = [i for i in staff if i != eid]
    return others or staff


async def workflow(db, e, kind, p):
    valid(p.enabled, "درخواست گواهی در این سایت فعال نیست.")
    mode = getattr(p, kind)
    local = await local_staff(db, p, e.id, e.site_id)
    remote = []
    if mode != "off":
        dest = (
            await policy(db, p.destination)
            if p.destination and p.destination != e.site_id
            else None
        )
        if dest and dest.enabled:
            remote = await available(db, set(dest.hr) - {e.id}, p.destination)
        if mode == "required":
            valid(remote, "ارجاع اجباری است و مسئول دفتر مرکزی در دسترس نیست.")
    valid(local, "مسئول منابع انسانی سایت مبدأ برای تحویل لازم است.")
    steps = []
    for step in p.steps:
        if step == "unit":
            manager = await LoanService(db).resolve_unit_manager(e)
            if (not manager or manager == e.id) and e.id == p.manager:
                continue
            valid(
                manager and manager != e.id,
                "سرپرست معتبر یافت نشد. با منابع انسانی هماهنگ کنید.",
            )
            ids = await available(db, [manager])
        elif step == "manager":
            if e.id == p.manager:
                continue
            ids = await available(db, [p.manager], e.site_id)
        else:
            continue
        valid(ids, "یکی از مراحل مسئول فعال ندارد.")
        if step in ("manager", "unit") and any(
            x["key"] in ("manager", "unit") and x["ids"] == ids for x in steps
        ):
            continue
        steps.append(dict(key=step, ids=ids))
    if mode == "required":
        if "hr" in p.steps and local != [e.id]:
            steps.append(dict(key="hr", ids=local, mandatory_referral=True))
        steps.append(dict(key="issueHQ", ids=remote))
    else:
        valid(local, "مسئول دیگری برای صدور انتخاب کنید.")
        steps.append(dict(key="issue", ids=local, remote=remote))
    for x in steps:
        if x["key"] in ("hq", "issueHQ"):
            x["site"] = p.destination
        if x.get("remote"):
            x["remote_site"] = p.destination
    return steps


async def check_submission(db, u):
    try:
        await AccessGateService(db).check(u, FEATURE_CERTIFICATE_REQUEST)
    except AccessGateBlocked as exc:
        raise HTTPException(403, str(exc)) from exc


def action_name(event, names):
    actor = event.get("actor") or ""
    if not actor or actor == "کاربر " + str(event.get("user")):
        return names.get(event.get("user"), actor or "کاربر قبلی")
    return actor


async def actor_name(db, u):
    if u.employee_id:
        name = await db.scalar(
            select(E.first_name + " " + E.last_name).where(E.id == u.employee_id)
        )
        if isinstance(name, str) and name.strip():
            return name.strip()
    return "مدیر سامانه" if u.is_superuser else "کاربر " + str(u.id)


def effective_route(route):
    # Fold adjacent legacy steps only when the assignment stays identical.
    if len(route) < 2:
        return route
    before, last = route[-2:]
    pair = (before["key"], last["key"])
    if (
        pair in (("hr", "issue"), ("hq", "issueHQ"))
        and before.get("ids")
        and set(before["ids"]) == set(last["ids"])
        and before.get("site") == last.get("site")
    ):
        return effective_route([*route[:-2], last])
    if pair == ("hr", "issueHQ"):
        return [*route[:-2], {**before, "mandatory_referral": True}, last]
    return route


def progress(r, names=None, staff=None):
    names = names or {}
    staff = staff or {}
    # Older records only saved actions, not the role at the time of each decision.
    done = []
    for event in r.history:
        action = event["action"]
        if action in ("submit", "resubmit"):
            done = [dict(role="submit", state="done")]
        elif action in (
            "approve",
            "issue",
            "deliver",
            "refer",
            "reject",
            "return",
            "receive",
            "approve_void",
            "void",
        ):
            fallback = {
                "approve": "approval",
                "issue": "issue",
                "deliver": "delivery",
                "refer": "refer",
            }.get(action, "approval")
            role = event.get("stage") or fallback
            if action in ("approve_void", "void"):
                role = "voidReview"
            if action == "refer":
                role = "refer"
            done.append(
                dict(
                    role=role,
                    state="current" if action in ("reject", "return") else "done",
                )
            )
            person = action_name(event, names)
            if event.get("actor") or event.get("user"):
                done[-1]["person"] = person
            if action in ("reject", "return"):
                done[-1]["decision"] = action
    for index, step in enumerate(effective_route(r.route)):
        done.append(dict(role=step["key"], state="current" if not index else "waiting"))
        people = [staff[i]["label"] for i in step.get("ids", []) if i in staff]
        if people:
            done[-1]["person"] = "، ".join(people)
    if r.state == "pending" and any(x["key"] == "issueHQ" for x in r.route):
        done.append(dict(role="receive", state="waiting"))
    if r.state in ("pending", "transit"):
        done.append(dict(role="delivery", state="waiting"))
    return done


async def record(
    db, u, r, action, note="", decision=False, stage=None, transferred_to=None
):
    r.actors = r.route[0]["ids"] if r.route else []
    r.history = [
        *r.history,
        dict(
            action=action,
            user=u.id,
            actor=await actor_name(db, u),
            decision=decision,
            combined=action in ("refer", "issue") and u.employee_id != r.employee_id,
            stage=stage,
            note=note,
            time=datetime.now(timezone.utc).isoformat(),
        ),
    ]
    if r.pickup_notice_id and action in (
        "redirect",
        "request_void",
        "approve_void",
        "void",
        "deliver",
        "receive",
    ):
        now = datetime.now(timezone.utc)
        await db.execute(
            update(Notice)
            .where(
                Notice.id == r.pickup_notice_id,
                or_(Notice.expire_at.is_(None), Notice.expire_at > now),
            )
            .values(expire_at=now)
        )
        r.pickup_notice_id = None
    await db.flush()
    if action == "withdraw":
        return
    key = {
        "request_void": "review",
        "approve_void": "void",
        "deny_void": "denied",
        "void": "void",
    }.get(action, r.state)
    if action == "transfer":
        key = {"receive": "transit", "voidReview": "review"}.get(
            r.route[0]["key"], "pending"
        )
    await send_event(db, u, r, key, transferred_to if action == "transfer" else None)
    if action == "deny_void" and r.state in ("pending", "transit"):
        await send_event(db, u, r, r.state)


async def send_event(db, u, r, key, transferred_to=None):
    task = key in ("pending", "transit", "review")
    ids = [transferred_to] if transferred_to else r.actors if task else [r.employee_id]
    users = list(
        await db.scalars(
            select(User.id).where(User.employee_id.in_(ids), User.is_active)
        )
    )
    messages = (await policy(db, r.site_id)).messages
    office = "منابع انسانی مبدأ"
    if key in ("issued", "transit", "denied"):
        site_name = await db.scalar(select(Site.name).where(Site.id == r.site_id))
        if isinstance(site_name, str):
            office = "منابع انسانی " + site_name
    notice = publish_result(db, r, u, key, messages, office)
    if notice is not None and r.state == "issued" and key in ("issued", "denied"):
        await db.flush()
        r.pickup_notice_id = notice.id
    text = render(messages[key], r, office, key)
    if r.info.get("name") and r.info["name"] not in text:
        text = r.info["name"] + " · " + text
    await enqueue_event_push(
        db,
        users,
        f"/certificates?id={r.id}",
        text,
        event_key=business_event_key("certificate", r.id, len(r.history), key),
        certificate_employee_id=(r.employee_id if not task and not users else None),
    )


@router.post("")
async def submit(
    f: Form, db: DB, u: Actor, eid: int | None = None, submission: UUID | None = None
):
    e = await employee(db, u, eid)
    token = digest = None
    if submission:
        token = f"{u.id}:{submission}"
        digest = hashlib.sha256(
            json.dumps([e.id, f.model_dump()], sort_keys=True).encode()
        ).hexdigest()
        await db.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(token, 0)))
        )
        existing = await db.scalar(select(C).where(C.submission_key == token))
        if existing:
            require(
                existing.employee_id == e.id and existing.submission_digest == digest,
                "اطلاعات با ثبت قبلی متفاوت است. ابتدا درخواست‌های ثبت‌شده را بررسی کنید.",
                409,
            )
            return {"id": existing.id}

    if e.id == u.employee_id:
        await check_submission(db, u)
    info = details(await identity(db, e), f)
    p = await policy(db, e.site_id)
    route = await workflow(db, e, f.kind, p)
    r = C(
        site_id=e.site_id,
        employee_id=e.id,
        info={**info, "manual": e.id != u.employee_id},
        submission_key=token,
        submission_digest=digest,
        route=route,
        actors=route[0]["ids"],
        history=[],
        state="pending",
    )
    db.add(r)
    await record(db, u, r, "submit")
    await db.commit()
    return {"id": r.id}


def work_day(value, end=False):
    import jdatetime
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    if not value:
        return None
    try:
        if not re.fullmatch(r"1[34]\d\d/\d\d/\d\d", value):
            raise ValueError
        day = jdatetime.date(*map(int, value.split("/"))).togregorian()
        return datetime.combine(
            day + timedelta(days=int(end)), datetime.min.time(), ZoneInfo("Asia/Tehran")
        )
    except (ValueError, OverflowError):
        raise HTTPException(400, "تاریخ شمسی معتبر انتخاب کنید.")


def task_group(step):
    if step in ("unit", "manager"):
        return "approval"
    return {"delivery": "delivery", "receive": "receive", "voidReview": "void"}.get(
        step, "issue"
    )


@router.get("/worklist")
async def worklist(
    db: DB,
    u: Actor,
    view: Literal["inbox", "past"],
    page: int = Query(1, ge=1, le=1000000),
    q: str = Query("", max_length=100),
    kind: Literal["employment", "deduction"] | None = None,
    group: Literal["approval", "issue", "receive", "delivery", "void"] | None = None,
    sid: int | None = None,
    state: (
        Literal[
            "pending",
            "issued",
            "delivered",
            "returned",
            "rejected",
            "transit",
            "voided",
            "void_pending",
        ]
        | None
    ) = None,
    action: (
        Literal[
            "approve",
            "reject",
            "return",
            "issue",
            "refer",
            "receive",
            "deliver",
            "approve_void",
            "deny_void",
        ]
        | None
    ) = None,
    since: str | None = None,
    until: str | None = None,
    delivery_code: str | None = Query(None, max_length=64),
):
    from sqlalchemy import column, DateTime, cast, true, case
    from sqlalchemy.dialects.postgresql import JSONB

    past = view == "past"
    eid = u.employee_id or -1
    start, stop = work_day(since), work_day(until, True)
    valid(not start or not stop or start < stop, "بازه تاریخ نامعتبر است.")
    valid(not past or not (group or delivery_code), "فیلتر کارتابل نامعتبر است.")
    valid(past or not (action or start or stop or state), "فیلتر سوابق نامعتبر است.")
    scope_clause = (
        C.history.contains([{"user": u.id, "decision": True}])
        if past
        else inbox_condition(eid)
    )
    # Scope is identical to the detail API. Only site names within this scope may be listed.
    role = C.route[0]["key"].astext
    current_state = case((C.commitment == "void", "voided"), else_=C.state)
    criteria = []
    digits = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    code = C.info["code"].astext
    if delivery_code is not None:
        exact = delivery_code.strip().translate(digits)
        valid(exact and group == "delivery", "کد پرسنلی را برای تحویل وارد کنید.")
        criteria.append(code == exact)
    elif q.strip():
        term = q.strip().translate(digits)
        criteria.append(
            or_(
                code.contains(term, autoescape=True),
                func.translate(C.info["name"].astext, "يك", "یک").contains(
                    term.translate(str.maketrans("يك", "یک")), autoescape=True
                ),
            )
        )
    if kind:
        criteria.append(C.info["kind"].astext == kind)
    if state:
        criteria.append(current_state == state)
    if sid is not None:
        criteria.append(C.site_id == sid)
    # One row per request. With history filters, show the latest matching decision.
    events = (
        func.jsonb_array_elements(C.history)
        .table_valued(column("ev", JSONB), with_ordinality="seq")
        .render_derived()
    )
    ev = events.c.ev
    instant = cast(ev["time"].astext, DateTime(timezone=True))
    latest = (
        select(instant.label("at"), ev["action"].astext.label("action"))
        .select_from(events)
        .correlate(C)
    )
    if past:
        latest = latest.where(ev.contains({"user": u.id, "decision": True}))
        if action:
            latest = latest.where(ev["action"].astext == action)
        if start:
            latest = latest.where(instant >= start)
        if stop:
            latest = latest.where(instant < stop)
    else:
        latest = latest.where(
            ev["action"].astext.notin_(["active", "settled"]),
            ev["future_only"].astext.is_distinct_from("true"),
        )
    last = latest.order_by(events.c.seq.desc()).limit(1).lateral()
    # Grouped totals do not load descriptions, full history, recipient identities or attachments.
    base = (
        select(
            C.site_id,
            Site.name,
            role.label("role"),
            func.count().filter(*criteria).label("amount"),
        )
        .select_from(C)
        .join(Site, Site.id == C.site_id)
        .where(scope_clause, C.state != "withdrawn")
    )
    if past and (action or start or stop):
        base = base.outerjoin(last, true()).where(last.c.action.is_not(None))
    meta = (await db.execute(base.group_by(C.site_id, Site.name, role))).all()
    counts = {k: 0 for k in ("approval", "issue", "receive", "delivery", "void")}
    sites = {}
    hr = False
    for site, name, step, amount in meta:
        sites[site] = name
        bucket = task_group(step)
        counts[bucket] += amount
        hr |= bucket != "approval"
    total = counts[group] if group else sum(counts.values())
    result = dict(
        items=[],
        page_size=10,
        total=total,
        counts=counts,
        sites=[dict(id=k, name=v) for k, v in sorted(sites.items())],
        hr=hr,
    )
    if not total or (page - 1) * 10 >= total:
        return result
    at = func.coalesce(last.c.at, C.created_at)
    stmt = (
        select(
            C.id,
            C.site_id,
            C.created_at.label("created"),
            (C.employee_id == eid).label("own"),
            C.info["name"].astext.label("name"),
            code.label("code"),
            C.info["unit"].astext.label("unit"),
            C.info["recipient"].astext.label("recipient"),
            C.info["kind"].astext.label("kind"),
            C.info["guarantee"].as_boolean().label("guarantee"),
            current_state.label("state"),
            role.label("step"),
            func.jsonb_array_length(C.history).label("version"),
            at.label("at"),
            last.c.action.label("action"),
            C.route[0]["mandatory_referral"].as_boolean().label("mandatory"),
        )
        .select_from(C)
        .join(last, true(), isouter=not past)
        .where(scope_clause, C.state != "withdrawn", *criteria)
    )
    if group:
        keys = {
            "approval": ["unit", "manager"],
            "issue": ["issue", "issueHQ", "hr", "hq"],
            "receive": ["receive"],
            "delivery": ["delivery"],
            "void": ["voidReview"],
        }
        stmt = stmt.where(role.in_(keys[group]))
    order = (at.desc(), C.id.desc()) if past else (at.asc(), C.id.asc())
    rows = (
        await db.execute(stmt.order_by(*order).offset((page - 1) * 10).limit(10))
    ).mappings()
    for entry in rows:
        row = dict(entry)
        own = row.pop("own")
        row["site_name"] = sites.get(row["site_id"], "")
        row["batch"] = (
            not past
            and not own
            and row["state"] == "pending"
            and row["step"] in ("unit", "manager")
        )
        if not past:
            row["days"] = max(0, (datetime.now(timezone.utc) - row["at"]).days)
            row.pop("action")
        result["items"].append(row)
    return result


class ApprovalRef(Input):
    id: int = Field(gt=0)
    version: int = Field(ge=0)


class BatchApproval(Input):
    items: list[ApprovalRef] = Field(min_length=1, max_length=10)
    note: str = Field(default="", max_length=1000)


@router.post("/batch-approve")
async def batch_approve(payload: BatchApproval, db: DB, u: Actor):
    versions = {item.id: item.version for item in payload.items}
    valid(len(versions) == len(payload.items), "درخواست تکراری انتخاب شده است.")
    require(u.employee_id)
    try:
        locked = list(
            await db.scalars(
                select(C)
                .where(C.id.in_(versions), inbox_condition(u.employee_id))
                .order_by(C.id)
                .with_for_update()
            )
        )
        require(
            len(locked) == len(versions),
            "کارتابل تغییر کرده است. فهرست را دوباره بررسی کنید.",
            409,
        )
        for r in locked:
            require(
                r.state == "pending"
                and r.route
                and r.route[0]["key"] in ("unit", "manager")
                and r.employee_id != u.employee_id,
                "فقط تأیید سرپرست یا مدیر سایت به‌صورت گروهی مجاز است.",
            )
            require(
                len(r.history) == versions[r.id], "وضعیت درخواست تغییر کرده است.", 409
            )
        for r in locked:
            await perform_action(
                r,
                Action(action="approve", version=versions[r.id], note=payload.note),
                db,
                u,
                commit=False,
            )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return {"approved": len(locked)}


@router.get("")
async def listing(
    db: DB,
    u: Actor,
    view: Literal["mine", "inbox", "past", "admin"] = "mine",
    sid: int | None = None,
    id: int | None = None,
    page: int = Query(1, ge=1),
    q: str = Query("", max_length=100),
    kind: Literal["employment", "deduction"] | None = None,
    status: (
        Literal[
            "pending",
            "issue",
            "transit",
            "issued",
            "returned",
            "void_pending",
            "closed",
        ]
        | None
    ) = None,
):
    mine = C.employee_id == (u.employee_id or -1)
    inbox = inbox_condition(u.employee_id or -1)
    past = C.history.contains([{"user": u.id, "decision": True}])
    admin = view == "admin"
    if admin:
        require(sid and await scope(db, u, "manage", sid))
        match = C.site_id == sid
    elif id:
        match = {"mine": or_(mine, inbox, past), "inbox": inbox, "past": past}[view]
    else:
        match = {"mine": mine, "inbox": inbox, "past": past}[view]
    stmt = select(C, Site.name).join(Site, Site.id == C.site_id).where(match)
    if not admin:
        stmt = stmt.where(C.state != "withdrawn")
    if id:
        stmt = stmt.where(C.id == id)
    if admin and kind:
        stmt = stmt.where(C.info["kind"].astext == kind)
    if admin and status:
        issue = C.route[0]["key"].astext.in_(["issue", "issueHQ"])
        closed = or_(
            C.state.in_(["withdrawn", "delivered", "voided", "rejected"]),
            C.commitment == "void",
        )
        filters = {
            "pending": (C.state == "pending") & ~issue,
            "issue": (C.state == "pending") & issue,
            "closed": closed,
        }
        stmt = stmt.where(
            filters.get(
                status, (C.state == status) & C.commitment.is_distinct_from("void")
            )
        )
    if q:
        stmt = stmt.where(
            or_(
                C.info["name"].astext.contains(q, autoescape=True),
                C.info["code"].astext.contains(q, autoescape=True),
                C.serial_no.contains(q, autoescape=True),
            )
        )
    page_rows = (
        await db.execute(
            stmt.add_columns(func.count().over())
            .order_by(C.id.desc())
            .offset((page - 1) * 10)
            .limit(10)
        )
    ).all()
    rows = [r for r, _, _ in page_rows]
    site_names = {r.site_id: n for r, n, _ in page_rows}
    total = page_rows[0][2] if page_rows else 0
    result = []
    subject_ids = {
        r.employee_id
        for r in rows[:10]
        if r.info["kind"] == "deduction" and (admin or u.employee_id in r.actors)
    }
    totals = {}
    if subject_ids:
        totals = {
            (site, eid): n
            for site, eid, n in await db.execute(
                select(C.site_id, C.employee_id, func.count())
                .where(C.employee_id.in_(subject_ids), C.commitment == "active")
                .group_by(C.site_id, C.employee_id)
            )
        }
    legacy = {
        h["user"]
        for r in rows
        for h in r.history
        if h.get("user")
        and (not h.get("actor") or h.get("actor") == "کاربر " + str(h["user"]))
    }
    names = {}
    if legacy:
        names = {
            uid: name
            for uid, name in await db.execute(
                select(User.id, E.first_name + " " + E.last_name)
                .join(E, E.id == User.employee_id)
                .where(User.id.in_(legacy))
            )
        }
    assigned = {
        i
        for r in rows
        for step in r.route
        for i in step.get("ids", []) + (step.get("remote", []) if admin else [])
    }
    unregistered = set()
    if admin:
        returned = {r.employee_id for r in rows if r.state == "returned"}
        if returned:
            unregistered = returned - set(
                await db.scalars(
                    select(User.employee_id).where(User.employee_id.in_(returned))
                )
            )
    staff = {}
    if assigned:
        staff = {
            e.id: {
                "label": f"{e.first_name} {e.last_name}",
                "site": e.site_id,
                "name": f"{e.first_name} {e.last_name} · {e.personnel_code}",
            }
            for e in await db.scalars(select(E).where(E.id.in_(assigned)))
        }
    live = set(await available(db, assigned)) if assigned else set()
    for r in rows:
        for x in r.route:
            home = stage_site(r, x)
            if home:
                for i in x["ids"]:
                    staff.setdefault(
                        i, dict(site=home, name="مسئول قبلی", label="مسئول قبلی")
                    )
    sole_sites = {}
    destinations = {}
    for r in rows[:10]:
        step = effective_route(r.route)[0] if r.route else {}
        expected = stage_site(r, step)
        eligible = [
            i
            for i in r.actors
            if i in live and (not expected or staff.get(i, {}).get("site") == expected)
        ]
        can = u.employee_id in eligible and (
            u.employee_id != r.employee_id or step.get("key") in SELF
        )
        if can and u.employee_id == r.employee_id:
            if r.site_id not in sole_sites:
                sole_sites[r.site_id] = await sole(db, r)
            can = sole_sites[r.site_id]
        can_refer = bool(step.get("remote"))
        if can_refer and can:
            cache_key = (r.site_id, step.get("remote_site"), tuple(step["remote"]))
            if cache_key not in destinations:
                destinations[cache_key] = bool(await destination(db, r, step))
            can_refer = destinations[cache_key]

        own_only = eligible == [r.employee_id] and u.employee_id == r.employee_id
        item = dict(
            id=r.id,
            info=r.info,
            progress=progress(r, names, staff),
            state=r.state,
            site_name=site_names[r.site_id],
            withdrawable=withdrawable(r),
            voidable=voidable(r),
            redirectable=legacy_hq(r),
            commitment=r.commitment,
            step=step.get("key"),
            can=can and view != "past",
            refer=can_refer,
            mandatory_referral=bool(step.get("mandatory_referral")),
            can_approve_void=reviewable(r, step),
            orphan=bool(admin and r.route and (not eligible or (own_only and not can))),
            acted=any(h.get("user") == u.id and h.get("decision") for h in r.history),
            version=len(r.history),
            created=r.created_at,
            mine=u.employee_id == r.employee_id,
            history=[
                dict(
                    action=h["action"],
                    combined=h.get("combined", False),
                    note=h["note"],
                    time=h["time"],
                    actor=action_name(h, names),
                    stage=h.get("stage"),
                )
                for h in r.history
            ],
        )
        if admin:
            item["subject_id"] = r.employee_id
            item["proxy_edit"] = (
                r.state == "returned"
                and r.employee_id in unregistered
                and r.info.get("manual", False)
            )
            item["assigned"] = {
                i: {
                    **staff[i],
                    "site": next(
                        (
                            stage_site(r, x)
                            for x in r.route
                            if i in x["ids"] and stage_site(r, x)
                        ),
                        staff[i]["site"],
                    ),
                    "roles": [
                        s["key"] if i in s["ids"] else "issueHQ"
                        for s in r.route
                        if i in s["ids"] + s.get("remote", [])
                    ],
                }
                for s in r.route
                for i in s["ids"] + s.get("remote", [])
                if i in staff
            }
        if (admin or can) and r.info["kind"] == "deduction":
            item["active"] = totals.get((r.site_id, r.employee_id), 0)
        result.append(item)
    return dict(items=result, total=total, page_size=10, more=page * 10 < total)


def withdrawable(r):
    return r.state in ("pending", "returned") and not any(
        h["action"] in ("approve", "issue", "refer") for h in r.history
    )


def voidable(r):
    return (
        r.state in ("pending", "returned")
        and not any(h["action"] == "issue" for h in r.history)
        and not withdrawable(r)
        and r.commitment not in ("void", "settled")
    )


def reviewable(r, step):
    return (
        r.state == "void_pending"
        and step.get("previous") in ("pending", "returned")
        and not any(h["action"] == "issue" for h in r.history)
    )


def legacy_hq(r):
    return (
        r.state == "issued"
        and r.commitment != "void"
        and not r.info.get("origin_delivery")
        and any(
            h["action"] == "issue" and h.get("stage") == "issueHQ" for h in r.history
        )
    )


SELF = {"issue", "delivery", "receive"}


def stage_site(r, step):
    return (
        r.site_id
        if step.get("key") in SELF | {"hr", "manager", "voidReview"}
        else step.get("site")
    )


async def sole(db, r):
    p = await policy(db, r.site_id)
    return await available(db, p.hr, r.site_id) == [r.employee_id]


async def destination(db, r, step):
    sid = step.get("remote_site") or (await policy(db, r.site_id)).destination
    if not sid or sid == r.site_id:
        return []
    p = await policy(db, sid)
    return (
        await available(db, set(step.get("remote", [])) - {r.employee_id}, sid)
        if p.enabled
        else []
    )


async def home_hr(db, r, review=False):
    p = await policy(db, r.site_id)
    ids = await local_staff(db, p, r.employee_id, r.site_id)
    if review and ids == [r.employee_id]:
        ids = (
            await available(db, [p.manager], r.site_id)
            if p.manager and p.manager != r.employee_id
            else []
        )
    valid(
        ids,
        (
            "مسئول مستقلی برای بررسی ابطال تعیین کنید."
            if review
            else "ابتدا مسئول فعال منابع انسانی سایت مبدأ را تعیین کنید."
        ),
    )
    return ids


@router.post("/{rid}/action")
async def act(rid: int, a: Action, db: DB, u: Actor):
    r = await db.scalar(select(C).where(C.id == rid).with_for_update())
    require(r, "درخواست پیدا نشد.", 404)
    return await perform_action(r, a, db, u, commit=True)


async def perform_action(r, a, db, u, *, commit):
    action = a.action
    note = a.note
    decision = False
    own = u.employee_id == r.employee_id
    route = effective_route(r.route)
    current = route[0] if route else {}
    step = current.get("key")
    require(len(r.history) == a.version, "وضعیت درخواست تغییر کرده است.", 409)
    if action in ("transfer", "active", "settled", "void", "redirect"):
        require(not own and await scope(db, u, "manage", r.site_id))
    elif action in ("withdraw", "request_void"):
        require(r.employee_id == u.employee_id)
    elif action == "resubmit":
        require(r.state == "returned")
        if not own:
            require(
                await scope(db, u, "manage", r.site_id) and r.info.get("manual", False)
            )
            require(
                not await db.scalar(
                    select(User.id).where(User.employee_id == r.employee_id).limit(1)
                ),
                "اصلاح پرونده با خود متقاضی است.",
            )
    else:
        require(u.employee_id in r.actors)
        if own:
            require(
                (step, action)
                in {
                    ("issue", "issue"),
                    ("issue", "refer"),
                    ("delivery", "deliver"),
                    ("receive", "receive"),
                }
                and await sole(db, r)
            )
        require(await available(db, [u.employee_id], stage_site(r, current)))
        decision = True
    if action == "withdraw":
        valid(withdrawable(r), "پس از اولین تأیید، حذف مجاز نیست.")
        r.route = []
        r.state = "withdrawn"
    elif action == "request_void":
        valid(
            r.state in ("pending", "returned"),
            "پس از صدور گواهی امکان درخواست ابطال وجود ندارد.",
        )
        valid(voidable(r) and note, "برای درخواست ابطال، وضعیت و دلیل را بررسی کنید.")
        r.route = [
            dict(key="voidReview", ids=await home_hr(db, r, True), previous=r.state),
            *route,
        ]
        r.state = "void_pending"
    elif action in ("approve_void", "deny_void"):
        valid(
            r.state == "void_pending" and step == "voidReview",
            "درخواست ابطال باز نیست.",
        )
        if action == "approve_void":
            valid(
                reviewable(r, current), "گواهی صادر شده است. درخواست ابطال را رد کنید."
            )
            r.state = "voided"
            r.commitment = "void"
            r.route = []
        else:
            valid(note, "دلیل رد ابطال را وارد کنید.")
            r.state = route[0]["previous"]
            r.route = route[1:]
    elif action == "redirect":
        valid(legacy_hq(r), "انتقال مجاز نیست.")
        r.route = [dict(key="receive", ids=await home_hr(db, r))]
        r.state = "transit"
    elif action == "receive":
        valid(r.state == "transit" and step == "receive", "ثبت دریافت مجاز نیست.")
        r.info = {**r.info, "origin_delivery": True}
        r.route = [dict(key="delivery", ids=route[0]["ids"])]
        r.state = "issued"
    elif action == "transfer":
        valid(
            a.old and a.new and a.old != a.new and a.new != r.employee_id and route,
            "انتقال امکان‌پذیر نیست.",
        )
        old = await db.get(E, a.old)
        expected_sites = {
            stage_site(r, x) or getattr(old, "site_id", None)
            for x in route
            if a.old in x["ids"]
        }
        expected_sites.update(
            x.get("remote_site") or getattr(old, "site_id", None)
            for x in route
            if a.old in x.get("remote", [])
        )
        valid(len(expected_sites) == 1, "سایت مرحله را بررسی کنید.")
        sid = expected_sites.pop()
        valid(
            sid
            and await scope(db, u, "manage", sid)
            and await available(db, [a.new], sid),
            "مسئول جایگزین باید فعال و متعلق به همان سایت باشد.",
        )
        valid(
            any(a.old in s["ids"] + s.get("remote", []) for s in route),
            "مسئول قبلی یافت نشد.",
        )

        def replace(ids):
            return sorted({a.new if i == a.old else i for i in ids})

        r.route = [
            {**s, "ids": replace(s["ids"]), "remote": replace(s.get("remote", []))}
            for s in route
        ]
        seen = set()
        merged = []
        for entry in r.route:
            if entry["key"] in ("unit", "manager"):
                group = tuple(entry["ids"])
                if group in seen:
                    continue
                seen.add(group)
            merged.append(entry)
        r.route = merged
        replacement = await db.get(E, a.new)
        previous = f"{old.first_name} {old.last_name}" if old else "مسئول قبلی"
        note = f"{previous} ← {replacement.first_name} {replacement.last_name}"
    elif action in ("active", "settled", "void"):
        valid(
            action != "settled" or r.state == "delivered",
            "تسویه پس از تحویل به پرسنل مجاز است.",
        )
        valid(
            r.info["kind"] == "deduction"
            and not legacy_hq(r)
            and r.state in ("issued", "delivered")
            and (
                (r.commitment == "active" and action in ("void", "settled"))
                or (not r.commitment and action in ("active", "void"))
            ),
            "تغییر وضعیت مجاز نیست.",
        )
        r.commitment = action
    elif action == "resubmit":
        if own:
            await check_submission(db, u)
        valid(a.form, "فرم را تکمیل کنید.")
        e = await employee(db, u, r.employee_id)
        require(e.site_id == r.site_id)
        valid(a.form.kind == r.info["kind"], "نوع گواهی را تغییر ندهید.")
        p = await policy(db, e.site_id)
        r.info = {**details(await identity(db, e), a.form), "manual": not own}
        r.route = await workflow(db, e, a.form.kind, p)
        r.state = "pending"
    elif action == "deliver":
        valid(
            not legacy_hq(r)
            and r.state == "issued"
            and step == "delivery"
            and r.commitment != "void",
            "تحویل مجاز نیست.",
        )
        r.state = "delivered"
        r.route = []
    else:
        valid(r.state == "pending", "این درخواست در انتظار اقدام نیست.")
        if action in ("reject", "return"):
            valid(note, "دلیل را وارد کنید.")
            r.state = "rejected" if action == "reject" else "returned"
            r.route = []
        elif action == "approve":
            valid(
                len(route) > 1 and not current.get("mandatory_referral"),
                "مرحله تأیید پایان یافته است.",
            )
            r.route = [
                x
                for x in route[1:]
                if not (
                    step in ("unit", "manager")
                    and x["key"] in ("unit", "manager")
                    and x["ids"] == route[0]["ids"]
                )
            ]
        elif action == "refer":
            mandatory = (
                step == "hr"
                and current.get("mandatory_referral")
                and len(route) == 2
                and route[1]["key"] == "issueHQ"
            )
            valid(
                mandatory
                or (step == "issue" and len(route) == 1 and current.get("remote")),
                "ارجاع مجاز نیست.",
            )
            target = (
                dict(remote=route[1]["ids"], remote_site=route[1].get("site"))
                if mandatory
                else current
            )
            remote = await destination(db, r, target)
            valid(
                remote,
                (
                    "دفتر مرکزی در دسترس نیست."
                    if mandatory
                    else "دفتر مرکزی در دسترس نیست. صدور محلی امکان‌پذیر است."
                ),
            )
            r.route = [
                dict(
                    key="issueHQ",
                    ids=remote,
                    site=target.get("remote_site")
                    or (await policy(db, r.site_id)).destination,
                )
            ]
        elif action == "issue":
            valid(
                len(route) == 1 and step in ("issue", "issueHQ"),
                "تأییدهای لازم کامل نشده است.",
            )
            year, m, d = get_current_jalali_date()
            remote = step == "issueHQ"
            local = (
                await home_hr(db, r)
                if remote
                else await available(db, route[0]["ids"], r.site_id)
            )
            valid(local, "مسئول تحویل سایت مبدأ مشخص نیست.")
            r.info = {
                **r.info,
                "issued": f"{year}/{m:02}/{d:02}",
                "origin_delivery": True,
            }
            r.route = [dict(key="receive" if remote else "delivery", ids=local)]
            r.state = "transit" if remote else "issued"
        else:
            valid(False, "عملیات نامعتبر است.")
    try:
        if action in ("active", "settled") or (
            action == "transfer" and (a.old not in r.actors or a.new in r.actors)
        ):
            r.actors = r.route[0]["ids"] if r.route else []
            r.history = [
                *r.history,
                dict(
                    action=action,
                    user=u.id,
                    actor=await actor_name(db, u),
                    decision=False,
                    future_only=action == "transfer",
                    note=note,
                    time=datetime.now(timezone.utc).isoformat(),
                ),
            ]
        else:
            if action == "void":
                r.route = []
            await record(db, u, r, action, note, decision, step, a.new)
        if commit:
            await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "اطلاعات درخواست معتبر نیست.")
    return {"ok": True}
