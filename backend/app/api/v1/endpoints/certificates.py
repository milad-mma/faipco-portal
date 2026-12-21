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
import re


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Settings(Input):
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
        valid(dest.enabled and dest.hr, "ابتدا منابع انسانی سایت مقصد را فعال کنید.")
    row = await locked_policy(db, sid)
    p.messages = normalized(row.policy.get("messages", {}))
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
    return dict(**await identity(db, e), enabled=(await policy(db, e.site_id)).enabled)


@router.get("/count")
async def count(db: DB, u: Actor, summary: bool = False):
    if not u.employee_id:
        return dict(count=0, history=False)
    inbox = C.actors.contains([u.employee_id])
    history = C.history.contains([{"user": u.id, "decision": True}])
    return dict(
        count=await db.scalar(select(func.count()).select_from(C).where(inbox)),
        history=not summary
        and bool(await db.scalar(select(C.id).where(history).limit(1))),
    )


async def workflow(db, e, kind, p):
    valid(p.enabled, "درخواست گواهی در این سایت فعال نیست.")
    mode = getattr(p, kind)
    local = await available(db, set(p.hr) - {e.id}, e.site_id)
    remote = []
    if mode != "off":
        dest = await policy(db, p.destination)
        if dest.enabled:
            remote = await available(db, set(dest.hr) - {e.id}, p.destination)
        valid(remote, "مسئول دفتر مرکزی در دسترس نیست.")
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
        elif step == "hr":
            ids = local
        elif mode == "required":
            ids = remote
        else:
            continue
        valid(ids, "یکی از مراحل مسئول فعال ندارد.")
        if step in ("manager", "unit") and any(
            x["key"] in ("manager", "unit") and x["ids"] == ids for x in steps
        ):
            continue
        steps.append(dict(key=step, ids=ids))
    if mode == "required":
        steps.append(dict(key="issueHQ", ids=remote))
    else:
        valid(local, "مسئول دیگری برای صدور انتخاب کنید.")
        steps.append(dict(key="issue", ids=local, remote=remote))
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
    for index, step in enumerate(r.route):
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
            stage=stage,
            note=note,
            time=datetime.now(timezone.utc).isoformat(),
        ),
    ]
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
    publish_result(db, r, u, key, messages)
    text = render(messages[key], r)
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
async def submit(f: Form, db: DB, u: Actor, eid: int | None = None):
    e = await employee(db, u, eid)
    if e.id == u.employee_id:
        await check_submission(db, u)
    info = details(await identity(db, e), f)
    p = await policy(db, e.site_id)
    route = await workflow(db, e, f.kind, p)
    r = C(
        site_id=e.site_id,
        employee_id=e.id,
        info=info,
        route=route,
        actors=route[0]["ids"],
        history=[],
        state="pending",
    )
    db.add(r)
    await record(db, u, r, "submit")
    await db.commit()
    return {"id": r.id}


@router.get("")
async def listing(
    db: DB,
    u: Actor,
    view: Literal["mine", "inbox", "past", "admin"] = "mine",
    sid: int | None = None,
    id: int | None = None,
    page: int = Query(1, ge=1),
    q: str = Query("", max_length=100),
):
    mine = C.employee_id == (u.employee_id or -1)
    inbox = C.actors.contains([u.employee_id or -1])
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
    for r in rows[:10]:
        can = u.employee_id in r.actors and u.employee_id != r.employee_id
        step = r.route[0] if r.route else {}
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
            refer=bool(step.get("remote")),
            version=len(r.history),
            created=r.created_at,
            mine=u.employee_id == r.employee_id,
            history=[
                dict(
                    action=h["action"],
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
            item["assigned"] = {
                i: {
                    **staff[i],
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
        r.state in ("pending", "returned", "transit", "issued", "delivered")
        and not withdrawable(r)
        and r.commitment not in ("void", "settled")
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


async def home_hr(db, r):
    p = await policy(db, r.site_id)
    ids = await available(db, set(p.hr) - {r.employee_id}, r.site_id)
    valid(ids, "ابتدا مسئول فعال منابع انسانی سایت مبدأ را تعیین کنید.")
    return ids


@router.post("/{rid}/action")
async def act(rid: int, a: Action, db: DB, u: Actor):
    r = await db.scalar(select(C).where(C.id == rid).with_for_update())
    require(r, "درخواست پیدا نشد.", 404)
    action = a.action
    note = a.note
    decision = False
    if action in ("transfer", "active", "settled", "void", "redirect"):
        require(await scope(db, u, "manage", r.site_id))
    elif action in ("withdraw", "request_void"):
        require(r.employee_id == u.employee_id)
    elif action == "resubmit":
        require(r.employee_id == u.employee_id and r.state == "returned")
    else:
        require(u.employee_id in r.actors and u.employee_id != r.employee_id)
        require(await available(db, [u.employee_id]))
        decision = True
    require(
        len(r.history) == a.version, "درخواست تغییر کرده است. صفحه را تازه کنید.", 409
    )
    route = r.route
    step = route[0]["key"] if route else None
    if step in ("receive", "delivery", "voidReview") and decision:
        require(
            await available(db, [u.employee_id], r.site_id),
            "این اقدام فقط در سایت مبدأ مجاز است.",
        )
    if action == "withdraw":
        valid(withdrawable(r), "پس از اولین تأیید، حذف مجاز نیست.")
        r.route = []
        r.state = "withdrawn"
    elif action == "request_void":
        valid(voidable(r) and note, "برای درخواست ابطال، وضعیت و دلیل را بررسی کنید.")
        r.route = [
            dict(key="voidReview", ids=await home_hr(db, r), previous=r.state),
            *route,
        ]
        r.state = "void_pending"
    elif action in ("approve_void", "deny_void"):
        valid(
            r.state == "void_pending" and step == "voidReview",
            "درخواست ابطال باز نیست.",
        )
        if action == "approve_void":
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
        valid(
            old
            and await scope(db, u, "manage", old.site_id)
            and await available(db, [a.new], old.site_id),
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
        note = f"{old.first_name} {old.last_name} ← {replacement.first_name} {replacement.last_name}"
    elif action in ("active", "settled", "void"):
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
        await check_submission(db, u)
        valid(a.form, "فرم را تکمیل کنید.")
        e = await employee(db, u)
        require(e.site_id == r.site_id)
        valid(a.form.kind == r.info["kind"], "نوع گواهی را تغییر ندهید.")
        p = await policy(db, e.site_id)
        r.info = details(await identity(db, e), a.form)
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
            valid(len(route) > 1, "مرحله تأیید پایان یافته است.")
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
            valid(step == "issue" and route[0].get("remote"), "ارجاع مجاز نیست.")
            r.route = [dict(key="issueHQ", ids=route[0]["remote"])]
        elif action == "issue":
            valid(step in ("issue", "issueHQ"), "تأییدهای لازم کامل نشده است.")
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
                    note=note,
                    time=datetime.now(timezone.utc).isoformat(),
                ),
            ]
        else:
            if action == "void":
                r.route = []
            await record(db, u, r, action, note, decision, step, a.new)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "اطلاعات درخواست معتبر نیست.")
    return {"ok": True}
