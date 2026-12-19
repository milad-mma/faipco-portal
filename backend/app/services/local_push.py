"""Authenticated local transport over the existing dispatch and OA snapshots."""
from datetime import datetime, timezone
from sqlalchemy import select, func
from app.models.employee import Employee
from app.models.notice import Notice
from app.models.notice_read import NoticeRead
from app.models.office_automation import OaNotificationOutbox as Office, OaNotificationPref
from app.models.push_dispatch import PushDispatchDelivery as Delivery, PushDispatchJob as Job, OfficePushReceipt
from app.models.push_subscription import PushSubscription
from app.models.user_session import UserSession
from app.services import notification_templates
from app.services.push_service import delivery_message, eligible_subscriptions, push_body
from app.services.push_receipts import issue_receipt

PAGE = 12


async def wake_browsers(db, users):
    # PostgreSQL delivers these opaque wakeups only after the snapshot commits.
    ids = sorted(set(users))
    for start in range(0, len(ids), 400):
        await db.execute(select(func.pg_notify("faipco_web_pending", ",".join(map(str, ids[start:start+400])))))


async def pending_web(db, user, marker, endpoint, cursor=0, office_cursor=0):
    from app.services.push_dispatch import dispatch_origin, can_defer, RETRY_WINDOW
    from app.services.push_audience import restrict_business_audience, restrict_delivery_audience
    from app.services.notice_service import NoticeService
    from app.services.oa_notification_outbox import _current_recipient
    empty = {"items": [], "more": False}
    if not marker:
        return empty
    sub = await db.scalar(eligible_subscriptions({user.id}).where(
        UserSession.sid == marker, PushSubscription.endpoint == endpoint,
        PushSubscription.native_device_id.is_(None)))
    if not sub:
        return empty
    now = datetime.now(timezone.utc)
    jobs = (await db.execute(select(Delivery.id, Job).join(Job, Job.id == Delivery.job_id).where(
        Delivery.id > cursor, Delivery.user_id == user.id, Delivery.session_id == sub.session_id,
        Delivery.subscription_id == sub.id, Delivery.status == "pending", Delivery.received_at.is_(None),
        Job.status == "pending", Job.origin == dispatch_origin(), Job.deadline_at > now,
    ).order_by(Delivery.id).limit(PAGE+1).execution_options(populate_existing=True))).all()
    offices = (await db.scalars(select(Office).where(
        Office.id > office_cursor, Office.status == "pending", Office.created_at > now - RETRY_WINDOW,
        Office.payload["_delivery"]["bindings"][str(sub.id)].as_integer() == sub.session_id,
        ~select(OfficePushReceipt.event_id).where(OfficePushReceipt.event_id == Office.id,
            OfficePushReceipt.subscription_id == sub.id, OfficePushReceipt.session_id == sub.session_id).exists()
    ).order_by(Office.id).limit(PAGE+1).execution_options(populate_existing=True))).all()
    if not jobs and not offices:
        return empty
    name = None
    if user.employee_id:
        emp = (await db.execute(select(Employee.first_name,Employee.last_name)
                               .where(Employee.id == user.employee_id))).first()
        if emp:
            name = " ".join(filter(None, emp))
    items = []
    def add(key, url, body, priority, kind):
        msg = delivery_message(sub, marker, name, url, body, priority, kind, key, False)
        msg["receipt_token"] = issue_receipt(key, sub, local=True)
        items.append(msg)

    for cursor, job in jobs[:PAGE]:
        if user.id not in (job.user_ids or []):
            continue
        if job.notice_id is not None:
            allowed = await db.scalar(select(Notice.id).where(
                *NoticeService._recipient_filters(job.notice_id, user),
                ~select(NoticeRead.id).where(NoticeRead.notice_id == job.notice_id,
                                            NoticeRead.user_id == user.id).exists()))
            if not allowed:
                continue
        else:
            if user.id not in await restrict_business_audience(db, job):
                continue
            if can_defer(job) and not await restrict_delivery_audience(db,job,{user.id},now):
                continue
        add(job.key, job.url, await push_body(db, job.notice_type, job.body), job.priority, job.notice_type)
    for event in offices[:PAGE]:
        office_cursor = event.id
        p = event.payload
        snapshot = p["_delivery"]
        if sub.id not in snapshot.get("remaining", []) or user.id not in snapshot.get("recipient_user_ids", [user.id]):
            continue
        pref = await db.get(OaNotificationPref, p["employee_id"])
        if pref and p.get("event") in (pref.disabled_events or []):
            continue
        recipients, template, values = await _current_recipient(db,p)
        if user.id in recipients:
            add(event.key, p["url"], await notification_templates.render(db,p["site_id"],template,**values),
                p.get("priority","normal"), "normal")
    return {"items":items, "cursor":cursor, "office_cursor":office_cursor,
            "more":len(jobs)>PAGE or len(offices)>PAGE}
