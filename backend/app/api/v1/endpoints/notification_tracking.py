"""Read-only administrative view of dispatch and office automation deliveries."""
import re
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, String, cast, literal, or_, select, union_all
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_permission
from app.core.site_access import get_sites_with_permission
from app.models.notice import Notice
from app.models.advance import AdvanceRequest
from app.models.loan import LoanRequest
from app.services.notice_service import NoticeService
from app.db.session import get_db
from app.models.user import User
from app.models.employee import Employee
from app.models.office_automation import OaNotificationOutbox as Office
from app.models.push_dispatch import OfficePushReceipt, PushDispatchDelivery as Delivery, PushDispatchJob as Job
from app.services.push_dispatch import dispatch_origin

router = APIRouter(dependencies=[Depends(require_permission("system.logs"))])
Source = Literal["dispatch", "office"]


def page(rows, size):
    return {"items": [dict(row) for row in rows[:size]], "has_more": len(rows) > size}


MODULES = {
    "certificate": "درخواست گواهی",
    "family": "مشخصات خانوادگی", "leave": "مرخصی و تردد", "loan": "وام", "advance": "مساعده",
    "feedback": "بازخورد", "insurance": "بیمه", "careers": "استخدام", "birthday": "تولد",
    "photo": "عکس پرسنلی", "evaluation": "ارزیابی", "login_security": "امنیت ورود",
}
KINDS = {
    "pending":"در انتظار اقدام", "issued":"صدور گواهی", "delivered":"تحویل حضوری", "void":"ابطال گواهی",
    "new_letter": "نامه جدید", "cc": "رونوشت", "referral": "ارجاع", "cancelled": "لغو",
    "transfer": "انتقال", "approval": "درخواست تأیید", "returned": "بازگشت برای اصلاح",
    "reply": "پاسخ", "new_message": "پیام جدید", "follow_up": "پیگیری", "referral_follow": "پیگیری پیام ارجاع‌شده",
    "hr_submitted": "ارسال به منابع انسانی", "approver_pending": "در انتظار تأیید",
    "approved": "تأیید درخواست", "rejected": "رد درخواست", "paid": "پرداخت", "settled": "تسویه",
    "guarantor_requested": "درخواست ضمانت", "guarantor_left": "ترک کار ضامن",
    "guarantor_declined": "رد ضمانت", "to_finance_queue": "ارجاع به مالی", "to_finance": "ارجاع به مالی",
    "new": "ثبت درخواست", "reminder": "یادآوری", "result": "نتیجه ارزیابی", "left": "ترک کار",
    "summary": "خلاصه واکنش‌ها", "first_reaction": "اولین واکنش", "threshold": "هشدار ورود",
    "transition": "تغییر وضعیت", "approver_new": "درخواست جدید", "requester_approved": "تأیید درخواست",
    "requester_rejected": "رد درخواست", "forgotten_approved": "تأیید فراموشی ثبت تردد",
    "forgotten_rejected": "رد فراموشی ثبت تردد", "forgotten_supervisor": "بررسی فراموشی ثبت تردد",
    "hr_forgotten_pending": "بررسی منابع انسانی",
}


def message_reference(source, key):
    parts = key.split(":")
    module, kind, record, event = "اعلان عمومی", "اعلان", None, None
    if source == "office":
        module = "اتوماسیون اداری"
        if len(parts) >= 3 and parts[1].isdigit():
            kind, record = KINDS.get(parts[0], parts[0]), parts[1]
            event = parts[3] if len(parts) > 3 and parts[3] else None
    elif len(parts) == 4 and parts[:2] == ["dispatch", "notice"] and parts[2].isdigit():
        module, record = "اطلاعیه", parts[2]
        kind = "انتشار" if parts[3] == "publish" else "ارسال مجدد"
    elif len(parts) == 5 and parts[0] == "dispatch":
        module = MODULES.get(parts[1], parts[1])
        kind = KINDS.get(parts[4], parts[4])
        if parts[1]=="certificate":
            kind={"transit":"دریافت نسخه فیزیکی","review":"بررسی ابطال","denied":"رد ابطال","issued":"آماده تحویل"}.get(parts[4],kind)
        record = parts[2] if parts[2] != "unknown" else None
        event = parts[3]
    elif len(parts) >= 2:
        module = MODULES.get(parts[1], module)
    return {"module": module, "event_type": kind, "record_id": record, "event_id": event}


async def report_sites(db, viewer, codes):
    allowed = set()
    for code in codes:
        sites = await get_sites_with_permission(db, viewer, code)
        if sites is None:
            return None
        allowed.update(sites)
    return allowed


async def describe_messages(db, viewer, items):
    """Read current source labels in batches, respecting the module's report scope."""
    groups = {}
    for item in items:
        msg = item["message"]
        rid = msg["record_id"] or ""
        if item["source"] == "dispatch" and re.fullmatch(r"[0-9]{1,10}", rid) and int(rid) <= 2147483647:
            groups.setdefault(msg["module"], {}).setdefault(int(rid), []).append(msg)

    notices = groups.get("اطلاعیه")
    if notices:
        stmt = select(Notice.id, Notice.title).where(Notice.id.in_(notices))
        sites = await report_sites(db, viewer, ("notices.view", "notices.site_report"))
        if sites is not None:
            visible = Notice.sender_id == viewer.id
            if sites:
                targets = await NoticeService(db)._notice_ids_reaching_sites(list(sites))
                visible = or_(visible, Notice.id.in_(targets))
            stmt = stmt.where(visible)
        for rid, title in await db.execute(stmt):
            for msg in notices[rid]:
                msg["title"] = title

    for module, model, scope, specific in (
        ("مساعده", AdvanceRequest, "advances", AdvanceRequest.request_month),
        ("وام", LoanRequest, "loans", LoanRequest.type_title),
    ):
        records = groups.get(module)
        if not records:
            continue
        stmt = (select(model.id, Employee.first_name, Employee.last_name, Employee.personnel_code, specific)
                .join(Employee, Employee.id == model.employee_id).where(model.id.in_(records)))
        sites = await report_sites(db, viewer, (scope + ".view", scope + ".finance"))
        if sites is not None:
            stmt = stmt.where(or_(model.employee_id == viewer.employee_id, model.site_id.in_(sites)))
        for rid, first, last, code, detail in await db.execute(stmt):
            for msg in records[rid]:
                msg["title"] = f"{first} {last} ({code}) · {detail}"


async def personnel_matches(db, code):
    western = code.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    variants = {code, western, western.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")),
                western.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))}
    rows = await db.execute(select(Employee.id, User.id).select_from(Employee)
                            .outerjoin(User, User.employee_id == Employee.id)
                            .where(Employee.personnel_code.in_(variants)))
    pairs = rows.all()
    return {eid for eid, _ in pairs}, {uid for _, uid in pairs if uid is not None}


def click_scope(model, ids, users):
    # A personnel search for a unique account reports that account's outcome.
    # Otherwise require a click from each distinct target, across all pages.
    table, parent = ((Delivery, Delivery.job_id) if model is Job
                     else (OfficePushReceipt, OfficePushReceipt.event_id))
    clicks = select(func.count(func.distinct(table.user_id))).where(
        parent == model.id, table.opened_at.is_not(None))
    if users and len(users) == 1:
        clicks = clicks.where(table.user_id.in_(users))
        size = literal(1)
    else:
        size = (model.target_count if model is Job else
                func.jsonb_array_length(func.nullif(cast(ids, JSONB), cast(literal("null"), JSONB))))
    return func.coalesce(size, 0), clicks.correlate(model).scalar_subquery()


@router.get("")
async def events(source: Source | None = None, state: str = Query("", max_length=24),
                 q: str = Query("", max_length=100), offset: int = Query(0, ge=0),
                 db: AsyncSession = Depends(get_db), personnel_code: Annotated[str, Query(max_length=64)] = "",
                 viewer: User = Depends(get_current_user)):
    code = personnel_code.strip()
    employees, users = await personnel_matches(db, code) if code else (set(), set())
    if code and not employees:
        return page([], 30)
    queries = []
    for name, model in (("dispatch", Job), ("office", Office)):
        if source and source != name:
            continue
        ids = Job.user_ids if model is Job else Office.payload["_delivery"]["recipient_user_ids"]
        employee = literal(None) if model is Job else Office.payload["employee_id"].as_integer()
        size, clicks = click_scope(model, ids, users)
        query = select(size.label("scope_count"), ids[0].as_integer().label("first_user"), ids[1].as_integer().label("second_user"),
                       employee.label("employee_id"), literal(name).label("source"), model.id, model.key, model.status,
                       model.created_at, model.next_attempt_at)
        if model is Job:
            query = query.where(Job.origin == dispatch_origin(), Job.status != "purged")
        if code:
            if model is Job:
                matches = [cast(Job.user_ids, JSONB).contains([uid]) for uid in users]
                recorded = select(Delivery.id).where(Delivery.job_id == Job.id, Delivery.user_id.in_(users))
                query = query.where(or_(recorded.exists(), *matches))
            else:
                query = query.where(employee.in_(employees))
        if state:
            clicked = (size > 0) & (clicks == size)
            query = query.where(clicked if state == "clicked" else (model.status == state) & ~clicked)
        term = q.strip()
        if term:
            query = query.where(or_(model.key.contains(term, autoescape=True),
                                    cast(model.id, String) == term))
        queries.append(query)
    records = union_all(*queries).subquery()
    rows = await db.execute(select(records).order_by(records.c.created_at.desc(),
                            records.c.source, records.c.id.desc()).offset(offset).limit(31))
    result = page(rows.mappings().all(), 30)
    items = result["items"]
    user_ids = {item["first_user"] for item in items if item["first_user"] is not None}
    emp_ids = {item["employee_id"] for item in items if item["employee_id"] is not None}
    user_codes = dict((await db.execute(select(User.id, Employee.personnel_code)
                      .join(Employee, Employee.id == User.employee_id).where(User.id.in_(user_ids)))).all()) if user_ids else {}
    emp_codes = dict((await db.execute(select(Employee.id, Employee.personnel_code)
                     .where(Employee.id.in_(emp_ids)))).all()) if emp_ids else {}
    counts = {}
    for name, table, parent in (("dispatch", Delivery, Delivery.job_id),
                                ("office", OfficePushReceipt, OfficePushReceipt.event_id)):
        ids = [item["id"] for item in items if item["source"] == name]
        if not ids:
            continue
        stmt = select(parent, func.count(table.received_at), func.count(table.opened_at),
                      func.count(func.distinct(table.user_id)).filter(table.opened_at.is_not(None))).where(
            parent.in_(ids), or_(table.received_at.is_not(None), table.opened_at.is_not(None))).group_by(parent)
        if code and len(users) == 1:
            stmt = stmt.where(table.user_id.in_(users))
        for event_id, received, opened, people in await db.execute(stmt):
            counts[name, event_id] = (received, opened, people)
    for item in items:
        item["received_count"], item["opened_count"], people = counts.get((item["source"], item["id"]), (0, 0, 0))
        item["clicked"] = people == item.pop("scope_count") and people > 0
        uid, multiple = item.pop("first_user"), item.pop("second_user") is not None
        item["user_id"] = None if multiple else uid
        item["multiple_users"] = multiple
        if item["source"] == "office":
            item["personnel_code"] = emp_codes.get(item["employee_id"])
        elif code:
            item["personnel_code"] = code
            if len(users) == 1:
                item["user_id"] = next(iter(users))
        else:
            item["personnel_code"] = user_codes.get(item["user_id"])
        item["message"] = message_reference(item["source"], item["key"])
    await describe_messages(db, viewer, items)
    return result


def safe_reason(value):
    # Older workers may persist arbitrary exception text containing provider URLs.
    if not value:
        return None
    if re.fullmatch(r"[a-z][a-z0-9_]{0,95}", value):
        return value
    return "see_server_logs"


async def add_transport(db, result, key):
    from app.models.push_dispatch import AndroidNotification as Inbox
    from app.models.user_session import UserSession
    from app.models.mobile_device import MobileDevice
    from app.services.session_service import device_label
    from datetime import datetime, timezone
    items = result["items"]
    if not items:
        return
    rows = await db.execute(select(Inbox.subscription_id, Inbox.session_id, Inbox.state,
        Inbox.expires_at, Inbox.device_id, MobileDevice.manufacturer, MobileDevice.model)
        .outerjoin(MobileDevice, MobileDevice.id == Inbox.device_id).where(
            Inbox.event_key == key, Inbox.subscription_id.in_([i["subscription_id"] for i in items])))
    states = {(r[0],r[1]): r for r in rows}
    sessions = {i.get("session_id") for i in items if i.get("session_id")}
    browsers = {(s,u):device_label(ua) for s,u,ua in await db.execute(select(
        UserSession.id, UserSession.user_id, UserSession.user_agent).where(UserSession.id.in_(sessions)))} if sessions else {}
    names = {"local":"اعلان داخلی پرتال", "native":"اپ اندروید", "web":"وب‌پوش", "fallback":"وب‌پوش پشتیبان",
             "web_unknown":"وب‌پوش (نوع نامشخص)"}
    now = datetime.now(timezone.utc)
    for item in items:
        session_id = item.pop("session_id", None)
        row = states.get((item["subscription_id"],session_id))
        route = item.get("receipt_route")
        item["device_label"] = item.pop("receipt_device", None)
        if row:
            _, _, state, expiry, did, make, model = row
            if state in ("pending", "offered") and item["status"] == "accepted":
                item["display_status"] = "inbox_expired" if expiry.replace(tzinfo=expiry.tzinfo or timezone.utc) <= now else "inbox_waiting"
            elif state == "cancelled":
                item["display_status"] = "cancelled"
            if not route and item.get("received_at"):
                route = {"native":"native", "web_seen":"fallback"}.get(state)
            if not item["device_label"]:
                item["device_label"] = " ".join(x for x in (make, model, f"#{did}") if x)
            attempt = "وب‌پوش پشتیبان" if state in ("web","sending_web","web_showing","web_seen") else "اپ اندروید"
        else:
            browser = browsers.get((session_id,item.get("user_id")))
            item["device_label"] = item["device_label"] or browser
            attempt = "نامشخص"
        item["transport"] = names.get(route, "مسیر قدیمی نامشخص" if item.get("received_at") else f"بدون رسید · مسیر تلاش {attempt}")


async def unconfirmed_people(db, source, event_id, recipients, code, offset):
    """Count accounts, not subscriptions. A receipt on any device covers that account."""
    targets = set(recipients or [])
    if code.strip():
        _, matched = await personnel_matches(db, code.strip())
        targets.intersection_update(matched)
    table, parent = ((Delivery, Delivery.job_id) if source == "dispatch"
                     else (OfficePushReceipt, OfficePushReceipt.event_id))
    confirmed = set(await db.scalars(select(table.user_id).where(
        parent == event_id, or_(table.received_at.is_not(None), table.opened_at.is_not(None))).distinct()))
    missing = sorted(targets - confirmed)
    ids = missing[offset:offset+30]
    codes = dict((await db.execute(select(User.id, Employee.personnel_code).join(
        Employee, Employee.id == User.employee_id).where(User.id.in_(ids)))).all()) if ids else {}
    return {"items": [{"user_id":uid, "personnel_code":codes.get(uid)} for uid in ids],
            "has_more":offset+30 < len(missing), "unconfirmed":len(missing),
            "confirmed":len(targets)-len(missing), "audience_known":recipients is not None}


@router.get("/{source}/{event_id}")
async def event_detail(source: Source, event_id: int, offset: int = Query(0, ge=0),
                       without_receipt: bool = False,
                       db: AsyncSession = Depends(get_db), personnel_code: Annotated[str, Query(max_length=64)] = "",
                 viewer: User = Depends(get_current_user)):
    model = Job if source == "dispatch" else Office
    ids = Job.user_ids if model is Job else Office.payload["_delivery"]["recipient_user_ids"]
    users = set()
    if personnel_code.strip():
        _, users = await personnel_matches(db, personnel_code.strip())
    size, clicks = click_scope(model, ids, users)
    query = select(model, ((size > 0) & (clicks == size)).label("clicked")).where(model.id == event_id)
    if source == "dispatch":
        query = query.where(Job.origin == dispatch_origin(), Job.status != "purged")
    record = (await db.execute(query)).first()
    if record is None:
        raise HTTPException(404)
    event, clicked = record
    if source == "dispatch":
        job = event
        if without_receipt:
            return {**await unconfirmed_people(db, source, event_id, job.user_ids, personnel_code, offset), "clicked": clicked, "job_status": job.status}
        single_user = job.user_ids[0] if job.user_ids and len(job.user_ids) == 1 else None
        code = await db.scalar(select(Employee.personnel_code).join(User, User.employee_id == Employee.id)
                               .where(User.id == single_user)) if single_user is not None else None
        device_query = (select(Delivery.id, Delivery.subscription_id, Delivery.session_id, Delivery.receipt_route, Delivery.receipt_device, Delivery.user_id, Employee.personnel_code, Delivery.status,
                                       Delivery.received_at, Delivery.opened_at, Delivery.attempts, Delivery.next_attempt_at, Delivery.accepted_at,
                                       Delivery.last_error).select_from(Delivery)
                                .outerjoin(User, User.id == Delivery.user_id)
                                .outerjoin(Employee, Employee.id == User.employee_id).where(Delivery.job_id == event_id)
                                .order_by(Delivery.id))
        matched_users = []
        if personnel_code.strip():
            matched_users = sorted(users.intersection(job.user_ids or []))
            device_query = device_query.where(Delivery.user_id.in_(users))
        rows = await db.execute(device_query.offset(offset).limit(31))
        result = page(rows.mappings().all(), 30)
        for item in result["items"]:
            item["last_error"] = safe_reason(item["last_error"])
        await add_transport(db, result, job.key)
        message = message_reference(source, job.key)
        await describe_messages(db, viewer, [{"source": source, "message": message}])
        return {**result, "single_user_id": single_user, "personnel_code": code,
                "matched_user_ids": matched_users, "message": message,
                "clicked": clicked, "job_status": job.status, "target_count": job.target_count if job.initialized else None,
                "no_device_count": job.no_device_count if job.initialized else None,
                "deadline_at": job.deadline_at, "last_error": safe_reason(job.last_error)}
    payload = event.payload or {}
    tracking = payload.get("_delivery") or {}
    if without_receipt:
        return {**await unconfirmed_people(db, source, event_id, tracking.get("recipient_user_ids"), personnel_code, offset), "clicked": clicked, "job_status": event.status}
    employee_id = payload.get("employee_id")
    code = await db.scalar(select(Employee.personnel_code).where(Employee.id == employee_id)) if employee_id else None
    recipients = tracking.get("recipient_user_ids") or []
    single_user = recipients[0] if len(recipients) == 1 else None
    devices = [{"user_id": single_user, "personnel_code": code, "subscription_id": device, "status": status}
               for group, status in (("remaining", "pending"), ("sent", "accepted"),
                                     ("stale", "stale"), ("failed", "failed"))
               for device in tracking.get(group, [])]
    result = page(devices[offset:offset + 31], 30)
    by_device = {item["subscription_id"]: item for item in result["items"]}
    for sub, item in by_device.items():
        item["session_id"] = tracking.get("bindings", {}).get(str(sub))
    if by_device:
        receipts = await db.scalars(select(OfficePushReceipt).where(OfficePushReceipt.event_id == event_id,
                                    OfficePushReceipt.subscription_id.in_(by_device)))
        bindings = tracking.get("bindings", {})
        for receipt in receipts:
            if bindings.get(str(receipt.subscription_id)) == receipt.session_id:
                by_device[receipt.subscription_id].update(user_id=receipt.user_id, received_at=receipt.received_at,
                                                         opened_at=receipt.opened_at, receipt_device=receipt.receipt_device, receipt_route=receipt.receipt_route)
    await add_transport(db, result, event.key)
    return {**result, "clicked": clicked, "job_status": event.status, "target_count": len(recipients) or None, "employee_id": employee_id, "personnel_code": code, "single_user_id": single_user,
            "message": message_reference(source, event.key), "attempts": event.attempts, "last_error": safe_reason(event.last_error)}
