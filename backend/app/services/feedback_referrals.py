"""One private, site-bound delegation. No grants are written to the recipient account."""

from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select, or_, func
from sqlalchemy.orm import aliased

from app.models.employee import Employee, Department
from app.models.feedback import FeedbackMessage as M, FeedbackReply
from app.models.user import User, UserRole, Role
from app.models.site import Site
from app.models.evaluation import EvaluationManager, EvaluationDepartmentSupervisor
from app.models.leave_request import LeaveRequestApprover
from app.models.advance import AdvanceSettings
from app.models.loan import LoanSiteSettings
from app.schemas.feedback import FeedbackThreadOut
from app.services import notification_templates
from app.services.my_staff_service import _kara_sections, _code_key
from app.services.push_dispatch import business_event_key, enqueue_event_push
from app.services.feedback_service import FeedbackService, FeedbackAccessDenied, FeedbackNotFound


def site_managers(site):
    return or_(
        User.id.in_(
            select(UserRole.user_id)
            .join(Role, Role.id == UserRole.role_id)
            .where(Role.name == "site_manager", or_(UserRole.site_id == site, UserRole.site_id.is_(None)))
        ),
        Employee.id.in_(
            select(AdvanceSettings.site_manager_employee_id).where(
                AdvanceSettings.site_id == site, AdvanceSettings.is_enabled
            )
        ),
        Employee.id.in_(
            select(LoanSiteSettings.site_manager_employee_id).where(
                LoanSiteSettings.site_id == site, LoanSiteSettings.is_enabled
            )
        ),
    )


def staff(site):
    return (
        select(
            User.id,
            Employee.id.label("employee"),
            Employee.first_name,
            Employee.last_name,
            Employee.personnel_code,
            Department.name.label("department"),
        )
        .join(Employee, Employee.id == User.employee_id)
        .join(Site, Site.id == Employee.site_id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(User.is_active, Employee.is_active, Employee.is_enabled, Site.is_active, Site.id == site)
    )


async def management(db, user, msg, site):
    # Caller has already checked ordinary visibility for the message.
    if not site or user.id in (msg.sender_id, msg.referral_user_id):
        return {}
    if not user.is_superuser and not await db.scalar(
        staff(site).where(User.id == user.id, site_managers(site))
    ):
        return {}
    log = msg.referral_log or []
    return dict(
        can_refer=True,
        referral_version=len(log),
        referrals=[
            dict(event, note=event.get("note") if event["actor_id"] == user.id else None) for event in log
        ],
    )


async def candidates(db, site, actor):
    # Read KaraWeb only when opening or confirming a delegation.
    rows = await _kara_sections(db, site)
    # Several branches can share the same source database and employee numbers.
    units = (
        {
            _code_key(code)
            for code in await db.scalars(select(Department.code).where(Department.site_id == site))
        }
        if rows
        else set()
    )
    units.discard(None)
    codes = {_code_key(row.get("ManagerEmpNo")) for row in rows if _code_key(row.get("SecNo")) in units}
    codes.discard(None)
    depts = select(Department.id).where(Department.site_id == site)
    local = or_(
        site_managers(site),
        User.id.in_(select(Department.supervisor_user_id).where(Department.site_id == site)),
        Employee.id.in_(select(EvaluationManager.employee_id).where(EvaluationManager.site_id == site)),
        Employee.id.in_(
            select(EvaluationDepartmentSupervisor.employee_id).where(
                EvaluationDepartmentSupervisor.department_id.in_(depts)
            )
        ),
        Employee.id.in_(
            select(LeaveRequestApprover.approver_employee_id).where(
                LeaveRequestApprover.department_id.in_(depts)
            )
        ),
    )
    result = await db.execute(
        staff(site)
        .add_columns(local.label("local"))
        .where(User.id != actor)
        .order_by(Employee.last_name, Employee.first_name)
    )
    return [
        dict(
            id=r.id,
            employee=r.employee,
            name=f"{r.first_name} {r.last_name}",
            department=r.department,
            code=r.personnel_code,
        )
        for r in result
        if r.local or _code_key(r.personnel_code) in codes
    ]


async def manageable(db, user, mid, lock=False):
    try:
        msg, _, _, site, _ = await FeedbackService(db)._load_for_reviewer(user, mid, lock=lock)
    except (FeedbackNotFound, FeedbackAccessDenied):
        raise HTTPException(404, "پیام یافت نشد")
    if not await management(db, user, msg, site):
        raise HTTPException(403, "اجازهٔ ارجاع این پیام را ندارید.")
    return msg, site


async def change(db, user, mid, data):
    msg, site = await manageable(db, user, mid)
    previous_status = msg.status
    target = None
    if data.recipient:
        options = await candidates(db, site, user.id)
        target = next((r for r in options if r["id"] == data.recipient), None)
        if not target or target["id"] == msg.sender_id:
            raise HTTPException(409, "ارجاع به این حساب امکان‌پذیر نیست.")
    # Do not keep a PostgreSQL row lock during the external KaraWeb query.
    db.expire(msg)
    msg, current_site = await manageable(db, user, mid, lock=True)
    log = msg.referral_log or []
    if (
        site != current_site
        or len(log) != data.version
        or msg.status != previous_status
        or (target is not None and msg.status == "closed")
        or data.recipient == msg.referral_user_id
    ):
        raise HTTPException(409, "وضعیت پیام تغییر کرده است. گفتگو را دوباره باز کنید.")
    if target and not await db.scalar(
        staff(site).where(User.id == target["id"], Employee.id == target["employee"])
    ):
        raise HTTPException(409, "گیرنده در این سایت فعال نیست.")
    actor = await db.get(Employee, user.employee_id) if user.employee_id else None
    event = dict(
        action=("replace" if msg.referral_user_id else "assign") if target else "cancel",
        actor_id=user.id,
        actor=FeedbackService._display_name(user, actor),
        recipient=target["name"] if target else None,
        recipient_id=data.recipient,
        note=data.note.strip() if target else "",
        at=datetime.now(timezone.utc).isoformat(),
    )
    msg.referral_log = [*log, event]
    msg.referral_user_id = data.recipient
    msg.referral_site_id = site if target else None
    msg.referral_employee_id = target["employee"] if target else None
    if target:
        if msg.status == "answered":
            msg.status = "new"
        await db.flush()
        if not await alert(db, msg):
            raise HTTPException(409, "گیرنده در این سایت فعال نیست.")
    await db.commit()
    return await FeedbackService(db).get_thread(user, mid)


def inbox(uid):
    person = aliased(Employee)
    account = aliased(User)
    return (
        select(M, User, Employee, Site.name)
        .join(User, User.id == M.sender_id)
        .join(Employee, Employee.id == User.employee_id)
        .join(Site, Site.id == Employee.site_id)
        .join(account, account.id == M.referral_user_id)
        .join(person, person.id == account.employee_id)
        .where(
            M.referral_user_id == uid,
            M.sender_id != uid,
            M.is_deleted.is_(False),
            M.referral_site_id == Site.id,
            Site.is_active,
            account.is_active,
            M.referral_employee_id == person.id,
            person.site_id == Site.id,
            person.is_active,
            person.is_enabled,
        )
    )


async def pending(db, uid):
    q = (
        inbox(uid)
        .where(M.status.in_(("new", "in_review")))
        .with_only_columns(M.id, maintain_column_froms=True)
        .subquery()
    )
    return await db.scalar(select(func.count()).select_from(q))


async def alert(db, msg, reply=None):
    uid = msg.referral_user_id
    if not uid or not await db.scalar(
        inbox(uid).where(M.id == msg.id).with_only_columns(M.id, maintain_column_froms=True)
    ):
        return None
    kind = "referral" if not reply else "referral_follow"
    url = f"/feedback?tab=assigned&id={msg.id}"
    if reply:
        url += f"&reply={reply}"
    version = len(msg.referral_log)
    await enqueue_event_push(
        db,
        {uid},
        url,
        await notification_templates.render(db, None, "feedback.follow_up" if reply else "feedback.referral"),
        event_key=business_event_key("feedback", msg.id, f"{version}-{reply or 0}", kind),
    )
    return uid


async def delivery_users(db, msg, ids, event):
    uid = msg.referral_user_id
    if not uid or uid not in ids or event.split("-")[0] != str(len(msg.referral_log or [])):
        return set()
    allowed = await db.scalar(
        inbox(uid)
        .where(M.id == msg.id, M.status.in_(("new", "in_review")))
        .with_only_columns(M.id, maintain_column_froms=True)
    )
    return {uid} if allowed else set()


async def output(db, user, rows, svc=None):
    svc = svc or FeedbackService(db)
    enabled = await svc.is_profanity_reveal_enabled()
    stats = await svc._reply_stats([r[0].id for r in rows])
    items = [
        svc._message_out(
            msg,
            sender,
            emp,
            emp.site_id,
            site,
            viewer=user,
            profanity_reveal=enabled,
            reply_sites=None,
            stats=stats.get(msg.id),
        )
        for msg, sender, emp, site in rows
    ]
    return await svc.mark_items((r[0] for r in rows), items)


async def page(db, user, number):
    stmt = inbox(user.id).where(M.status.in_(("new", "in_review")))
    total = await pending(db, user.id)
    rows = (
        await db.execute(stmt.order_by(M.updated_at.desc(), M.id.desc()).offset((number - 1) * 10).limit(10))
    ).all()
    return dict(total=total, items=await output(db, user, rows) if rows else [])


async def thread(db, user, mid, body=None):
    stmt = inbox(user.id).where(M.id == mid)
    if body is not None:
        stmt = stmt.with_for_update(of=M).execution_options(populate_existing=True)
    row = (await db.execute(stmt)).first()
    if not row:
        raise HTTPException(404, "این ارجاع دیگر در دسترس شما نیست.")
    msg = row[0]
    svc = FeedbackService(db)
    if body is not None:
        if msg.status not in ("new", "in_review"):
            raise HTTPException(409, "این گفتگو قبلاً پاسخ داده شده یا بسته شده است.")
        reply = FeedbackReply(
            feedback_id=mid, author_user_id=user.id, is_from_sender=False, body=body.strip()
        )
        db.add(reply)
        msg.status = "answered"
        await db.flush()
        await svc._notify_sender_of_reply(msg, reply.id)
        await db.flush()
    message = (await output(db, user, [row], svc))[0]
    message.can_reply = msg.status in ("new", "in_review")
    replies = await svc._replies_out(msg, user, message.sender_id is not None, review=True)
    result = FeedbackThreadOut(message=message, replies=replies, referrals=[msg.referral_log[-1]])
    if body is not None:
        await db.commit()
    return result
