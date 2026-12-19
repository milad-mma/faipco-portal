"""Account-scoped login catch-up. Keep transport history separate from pending alerts."""
from datetime import timezone
from uuid import uuid4

from sqlalchemy import delete, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.models.employee import Employee
from app.models.evaluation_content import EvaluationPeriod as Period, EvaluationPeriodStatus
from app.models.evaluation_process import (Evaluation, EvaluationAssignment as Assignment,
    EvaluationAssignmentStatus, EvaluationStatus)
from app.models.notice import Notice, NoticeStatus, NoticeTarget, NoticeTargetType
from app.models.notice_read import NoticeRead
from app.models.push_dispatch import EvaluationAlert as Alert, PushDispatchJob as Job, PushDispatchDelivery as Delivery
from app.models.user import User
from app.services.push_dispatch import dispatch_origin, enqueue_event_push, utcnow

ROUTES = {"result": "/my-performance", "reminder": "/my-performance?tab=personnel"}
LABELS = {"start": "اطلاعیهٔ شروع ارزیابی عملکرد", "result": "نتیجهٔ ارزیابی عملکرد",
          "reminder": "یادآوری ارزیابی پرسنل"}


async def remember(db, key, kind, accounts, *, periods_by_employee=None, **fields):
    origin = dispatch_origin()
    rows = []
    for uid, eid in accounts:
        row = dict(user_id=uid, employee_id=eid, source_key=key, kind=kind, origin=origin, **fields)
        if periods_by_employee:
            row["period_ids"] = periods_by_employee[eid]
        rows.append(row)
    for offset in range(0, len(rows), 500):
        await db.execute(insert(Alert).values(rows[offset:offset+500]).on_conflict_do_nothing())


async def received(db, uid, key):
    employee = select(User.employee_id).where(User.id == uid).scalar_subquery()
    await db.execute(delete(Alert).where(or_(Alert.user_id == uid,
        Alert.user_id.is_(None) & (Alert.employee_id == employee)), Alert.origin == dispatch_origin(),
        or_(Alert.source_key == key, Alert.retry_key == key)))


def account_scope(user):
    return (Alert.user_id == user.id, Alert.employee_id == user.employee_id, Alert.origin == dispatch_origin())


async def valid_items(db, user, alerts, now):
    """Batch revalidate current permissions, even if a job was queued before a transfer."""
    if not alerts:
        return {}
    eid = user.employee_id
    period_ids = {pid for a in alerts for pid in (a.period_ids or [a.period_id]) if pid}
    periods = dict((await db.execute(select(Period.id, Period).where(
        Period.id.in_(period_ids), Period.is_disabled.is_(False)))).all())
    assignments = (await db.execute(select(Assignment.period_id, Assignment.status).where(
        Assignment.evaluator_employee_id == eid, Assignment.period_id.in_(periods)))).all()
    assigned = {pid for pid, _ in assignments}
    actionable = {pid for pid, status in assignments if status == EvaluationAssignmentStatus.pending
                  and periods[pid].status == EvaluationPeriodStatus.active and not periods[pid].incomplete_closed
                  and periods[pid].end_date.replace(tzinfo=periods[pid].end_date.tzinfo or timezone.utc) > now}
    notices = {a.notice_id for a in alerts if a.notice_id}
    if notices:
        notices = set(await db.scalars(select(Notice.id).join(NoticeTarget, NoticeTarget.notice_id == Notice.id)
            .where(Notice.id.in_(notices), Notice.is_deleted.is_(False), Notice.status == NoticeStatus.published,
                   NoticeTarget.target_type == NoticeTargetType.employee, NoticeTarget.target_id == eid,
                   or_(Notice.publish_at.is_(None), Notice.publish_at <= now),
                   or_(Notice.expire_at.is_(None), Notice.expire_at >= now),
                   ~select(NoticeRead.id).where(NoticeRead.user_id == user.id,
                                               NoticeRead.notice_id == Notice.id).exists())))
    results = {a.evaluation_id for a in alerts if a.evaluation_id}
    if results:
        results = set(await db.scalars(select(Evaluation.id).join(Assignment, Assignment.id == Evaluation.assignment_id)
            .where(Evaluation.id.in_(results), Evaluation.status == EvaluationStatus.submitted,
                   Assignment.target_employee_id == eid, Assignment.period_id.in_(periods))))
    items = {}
    for a in alerts:
        ids = set(a.period_ids or [a.period_id])
        if a.kind == "result":
            if a.evaluation_id not in results or a.period_id not in periods:
                continue
        elif not ids & assigned or (a.kind == "start" and a.notice_id not in notices):
            continue
        historical = a.kind != "result" and not ids & actionable
        items[a.id] = dict(id=a.id, title=LABELS[a.kind], created_at=a.created_at, historical=historical,
                           period="، ".join(periods[p].title for p in sorted(ids & periods.keys())
                                           if a.kind == "result" or p in assigned),
                           url=f"/notices/{a.notice_id}" if a.kind == "start" else ROUTES[a.kind])
    return items


async def retry_audience(db, job, ids):
    """Delayed jobs must still belong to this exact account and employee at send time."""
    row = (await db.execute(select(Alert, User).join(User, User.id == Alert.user_id)
        .join(Employee, Employee.id == Alert.employee_id).where(
            Alert.retry_key == job.key, Alert.origin == dispatch_origin(), User.id.in_(ids),
            User.employee_id == Alert.employee_id, User.is_active.is_(True),
            Employee.is_active.is_(True), Employee.is_enabled.is_(True)))).first()
    if not row:
        return set()
    alert, user = row
    return {user.id} if await valid_items(db, user, [alert], utcnow()) else set()


async def sync(db, user):
    """One indexed lookup on an empty login. Lock per-account rows to serialize concurrent logins."""
    now = utcnow()
    alerts = list(await db.scalars(select(Alert).join(Employee, Employee.id == Alert.employee_id)
        .join(User, User.employee_id == Employee.id)
        .where(User.id == user.id, User.is_active.is_(True), Employee.id == user.employee_id,
               or_(Alert.user_id == user.id, Alert.user_id.is_(None)), Alert.origin == dispatch_origin(),
               Employee.is_active.is_(True), Employee.is_enabled.is_(True))
        .order_by(Alert.id).with_for_update(of=Alert)))
    if not alerts:
        return []
    # Recheck persisted receipts in case the worker stopped after writing
    # a receipt and before clearing its inbox entry.
    keys = {k for a in alerts for k in (a.source_key, a.retry_key) if k}
    jobs = {j.key:j for j in await db.scalars(select(Job).where(
        Job.key.in_(keys), Job.origin == dispatch_origin()))}
    states = await db.execute(select(Job.key, Delivery.status, Delivery.received_at)
        .join(Delivery, Delivery.job_id == Job.id).where(
            Job.origin == dispatch_origin(), Job.key.in_(keys), Delivery.user_id == user.id))
    confirmed, accepted = set(), set()
    for key, status, timestamp in states:
        if timestamp:
            confirmed.add(key)
        if status == "accepted":
            accepted.add(key)
    remaining = [a for a in alerts if not {a.source_key, a.retry_key} & confirmed]
    items = await valid_items(db, user, remaining, now)
    for alert in alerts:
        if alert.id not in items:
            await db.delete(alert)
            continue
        alert.user_id = user.id
        key = alert.retry_key or alert.source_key
        job = jobs.get(key)
        # Provider acceptance can mean "queued in Android inbox". Keep
        # authorization until receipt, but never schedule a duplicate push.
        if key in accepted or (job and job.status == "pending" and
                (job.user_ids is None or user.id in job.user_ids) and
                job.deadline_at.replace(tzinfo=job.deadline_at.tzinfo or timezone.utc) > now):
            continue
        alert.retry_key = f"dispatch:evaluation:{alert.id}:{uuid4().hex}:catchup"
        day = alert.created_at.replace(tzinfo=alert.created_at.tzinfo or timezone.utc)
        from app.services.evaluation_start_notice import local_date
        day = local_date(day)
        body = f"پیام قبلی · {LABELS[alert.kind]} · {day}"
        if items[alert.id]["historical"]:
            body += " · نیازی به اقدام نیست"
        await enqueue_event_push(db, {user.id}, items[alert.id]["url"], body, event_key=alert.retry_key)
    await db.commit()
    return list(items.values())
