"""Deliver the evaluation opening notice and its push jobs in one transaction."""
from collections import defaultdict
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import jdatetime
from sqlalchemy import func, select

from app.models.employee import Employee
from app.models.evaluation_content import EvaluationPeriod as Period, EvaluationPeriodStatus as Status
from app.models.evaluation_process import EvaluationAssignment as Assignment
from app.models.notice import Notice, NoticePriority, NoticeStatus, NoticeTarget, NoticeTargetType, NoticeType
from app.models.user import User
from app.services import notification_templates as templates
from app.services.push_dispatch import enqueue_notice_push
from app.services.evaluation_alerts import remember

PERSONNEL_URL = "/my-performance?tab=personnel"
LINK = f"[رفتن به ارزیابی پرسنل من]({PERSONNEL_URL})"
DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
TEHRAN = ZoneInfo("Asia/Tehran")


def local_date(value):
    local = value.replace(tzinfo=value.tzinfo or timezone.utc).astimezone(TEHRAN)
    day = jdatetime.date.fromgregorian(date=local.date())
    return f"{day.year:04}/{day.month:02}/{day.day:02} ساعت {local:%H:%M}".translate(DIGITS)


async def _publish(db, period, now):
    # A target may have several assignments with different forms in legacy periods.
    counts = await db.execute(
        select(Assignment.evaluator_employee_id, func.count(Assignment.target_employee_id.distinct()))
        .join(Employee, Employee.id == Assignment.evaluator_employee_id)
        .where(Assignment.period_id == period.id, Employee.is_active.is_(True), Employee.is_enabled.is_(True))
        .group_by(Assignment.evaluator_employee_id)
    )
    groups = defaultdict(list)
    for eid, count in counts:
        groups[count].append(eid)
    if not groups:
        return 0
    sender = period.created_by_user_id or await db.scalar(
        select(User.id).where(User.is_superuser.is_(True), User.is_active.is_(True)).order_by(User.id).limit(1)
    )
    if not sender:
        return 0
    texts = {item["key"]: item["text"] for item in await templates.list_templates(db, "evaluation", None)}
    values = dict(period=period.title, start=local_date(period.start_date), end=local_date(period.end_date))
    # Equal counts have identical content. Only individual employee targets grant access.
    accounts = defaultdict(list)
    for uid, eid, last_login in await db.execute(select(User.id, User.employee_id, User.last_login_at).where(
            User.employee_id.in_([eid for group in groups.values() for eid in group]))):
        accounts[eid].append((uid, last_login))
    for count, recipients in groups.items():
        fields = {**values, "count": str(count).translate(DIGITS)}
        notice = Notice(
            sender_id=sender, priority=NoticePriority.high, status=NoticeStatus.published,
            notice_type=NoticeType.normal, publish_at=now,
            title=templates.fill(texts["evaluation.start_title"], **fields)[:templates.MAX_TITLE],
            body=templates._fill(texts["evaluation.start_body"], fields).strip() + "\n\n" + LINK,
        )
        db.add(notice)
        await db.flush()
        db.add_all(NoticeTarget(notice_id=notice.id, target_type=NoticeTargetType.employee, target_id=eid)
                   for eid in recipients)
        # Open the notice inbox like other notices. The evaluation link belongs in the body.
        await enqueue_notice_push(
            db, notice, deadline=period.end_date.replace(tzinfo=period.end_date.tzinfo or timezone.utc)
        )
        await remember(db, f"dispatch:notice:{notice.id}:publish", "start",
                       [(uid, eid) for eid in recipients
                        for uid, last_login in (accounts[eid] or [(None, None)]) if last_login is None],
                       notice_id=notice.id, period_id=period.id)
    period.start_notice_pending = False
    return sum(map(len, groups.values()))


async def publish_due(db, now=None):
    """Skip periods already locked by another worker. A failed commit leaves the flag set."""
    now = now or datetime.now(timezone.utc)
    periods = list(await db.scalars(
        select(Period).where(
            Period.start_notice_pending.is_(True),
            Period.status.in_((Status.scheduled, Status.active)),
            Period.start_date <= now, Period.end_date > now,
            Period.is_disabled.is_(False), Period.incomplete_closed.is_(False),
        ).order_by(Period.id).with_for_update(skip_locked=True).execution_options(populate_existing=True)
    ))
    sent = 0
    for period in periods:
        if period.status == Status.scheduled:
            period.status = Status.active
        sent += await _publish(db, period, now)
    await db.commit()
    return sent
