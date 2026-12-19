"""Login fallback tests. No network calls, real membership and event records."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, func
from app.services import evaluation_alerts as inbox, evaluation_start_notice as start
from app.services.evaluation_process_service import EvaluationProcessService
from app.services.push_audience import restrict_delivery_audience
from app.api.v1.endpoints.evaluation_process import acknowledge_alert
from tests.test_evaluation_start_notice import db, NOW


async def opening(db):
    await start.publish_due(db, NOW)
    user = await db.get(start.User, 11)
    row = await db.scalar(select(inbox.Alert).where(inbox.Alert.user_id == 11))
    job = await db.scalar(select(inbox.Job).where(inbox.Job.key == row.source_key))
    return user, row, job


@pytest.mark.asyncio
async def test_expired_opening_login_retry_is_personal_and_idempotent(db):
    user, row, job = await opening(db)
    job.status = "expired"
    await db.commit()
    entries = await inbox.sync(db, user)
    assert len(entries) == 1 and entries[0]["url"] == f"/notices/{row.notice_id}"
    key = row.retry_key
    assert key and key != job.key
    retry = await db.scalar(select(inbox.Job).where(inbox.Job.key == key))
    assert retry.user_ids == [11] and retry.url == entries[0]["url"]
    assert await restrict_delivery_audience(db, retry, {11,12}, inbox.utcnow()) == {11}
    await inbox.sync(db,user)
    assert row.retry_key == key
    await acknowledge_alert(row.id, db, await db.get(start.User,12))
    assert len(await inbox.sync(db,user)) == 1
    await acknowledge_alert(row.id, db, user)
    assert not await inbox.sync(db,user)
    assert not await restrict_delivery_audience(db, retry, {11}, inbox.utcnow())


@pytest.mark.asyncio
async def test_active_job_and_unconfirmed_acceptance_do_not_duplicate(db):
    user, row, job = await opening(db)
    job.deadline_at = inbox.utcnow()+timedelta(days=1)
    await db.commit()
    assert await inbox.sync(db,user)
    assert not row.retry_key
    job.status = "accepted"
    db.add(inbox.Delivery(job_id=job.id,subscription_id=1,session_id=2,user_id=11,
                          status="accepted",next_attempt_at=NOW))
    await db.commit()
    assert await inbox.sync(db,user)
    assert not row.retry_key
    await inbox.received(db, user.id, job.key)
    await db.commit()
    assert not await inbox.sync(db,user)


@pytest.mark.asyncio
async def test_no_replay_after_explicit_read_or_removed_assignment(db):
    user,row,job = await opening(db)
    db.add(inbox.NoticeRead(notice_id=row.notice_id, user_id=user.id))
    await db.commit()
    assert not await inbox.sync(db,user)
    other = await db.get(start.User,12)
    await db.delete(await db.scalar(select(start.Assignment).where(start.Assignment.evaluator_employee_id==2)))
    await db.commit()
    assert not await inbox.sync(db,other)


@pytest.mark.asyncio
async def test_reminders_after_login_and_account_isolation(db,monkeypatch):
    user,row,job = await opening(db)
    period = await db.get(start.Period,1)
    period.end_date = datetime.now(timezone.utc)+timedelta(days=1)
    await db.commit()
    service = EvaluationProcessService(db)
    from app.services import notification_templates
    monkeypatch.setattr(notification_templates,'get_text',AsyncMock(return_value="تعداد {count}"))
    await service.send_pending_evaluation_reminders()
    await service.send_pending_evaluation_reminders()
    pending = list(await db.scalars(select(inbox.Alert).where(inbox.Alert.user_id==11)))
    assert len(pending)==2
    for event in pending:
        task = await db.scalar(select(inbox.Job).where(inbox.Job.key==event.source_key))
        task.status = "expired"
    await db.commit()
    assert {e["url"] for e in await inbox.sync(db,user)} == {f"/notices/{next(a.notice_id for a in pending if a.kind == 'start')}","/my-performance?tab=personnel"}
    user.employee_id=3
    await db.commit()
    assert not await inbox.sync(db,user)


@pytest.mark.asyncio
async def test_result_unavailable_after_period_disabled(db):
    user,row,job = await opening(db)
    task = await db.scalar(select(start.Assignment).where(start.Assignment.target_employee_id==3))
    evaluation = inbox.Evaluation(assignment_id=task.id, assignment=task, submitted_at=NOW,
        status=inbox.EvaluationStatus.submitted,total_score=90,evaluator_name_snapshot="a",
        evaluator_personnel_code_snapshot="1",target_name_snapshot="b",target_personnel_code_snapshot="3",
        site_name_snapshot="site",form_title_snapshot="form",period_title_snapshot="period")
    db.add(evaluation)
    await db.flush()
    await EvaluationProcessService(db)._notify_target_of_submitted_evaluation(evaluation)
    await db.commit()
    target = await db.get(start.User,13)
    assert [r["url"] for r in await inbox.sync(db,target)] == ["/my-performance"]
    (await db.get(start.Period,1)).is_disabled=True
    await db.commit()
    assert not await inbox.sync(db,target)


@pytest.mark.asyncio
async def test_first_login_after_opening_reminder_and_result(db, monkeypatch):
    from app.services import notification_templates
    (await db.get(start.User,11)).employee_id = None
    await db.commit()
    await start.publish_due(db,NOW)
    period = await db.get(start.Period,1)
    period.end_date = datetime.now(timezone.utc)+timedelta(days=1)
    await db.commit()
    monkeypatch.setattr(notification_templates,'get_text',AsyncMock(return_value="تعداد {count}"))
    service = EvaluationProcessService(db)
    await service.send_pending_evaluation_reminders()
    await service.send_pending_evaluation_reminders()
    task = start.Assignment(period_id=1,evaluator_employee_id=2,target_employee_id=1,form_id=1)
    db.add(task)
    await db.flush()
    evaluation = inbox.Evaluation(assignment_id=task.id, assignment=task, submitted_at=NOW,
        status=inbox.EvaluationStatus.submitted,total_score=90,evaluator_name_snapshot="a",
        evaluator_personnel_code_snapshot="2",target_name_snapshot="b",target_personnel_code_snapshot="1",
        site_name_snapshot="site",form_title_snapshot="form",period_title_snapshot="period")
    db.add(evaluation)
    await db.flush()
    await service._notify_target_of_submitted_evaluation(evaluation)
    await db.commit()
    rows = list(await db.scalars(select(inbox.Alert).where(inbox.Alert.employee_id==1)))
    assert len(rows)==3 and all(a.user_id is None for a in rows)
    first = start.User(id=90,username="first",employee_id=1,password_hash="dummy")
    db.add(first)
    for job in await db.scalars(select(inbox.Job)):
        job.status = "expired"
    await db.commit()
    entries=await inbox.sync(db,first)
    assert len(entries)==3 and all(a.user_id==first.id and a.retry_key for a in rows)
    assert {e["url"] for e in entries} == {f"/notices/{next(a.notice_id for a in rows if a.kind == 'start')}", "/my-performance", "/my-performance?tab=personnel"}
    assert len(await inbox.sync(db,first))==3
    assert await db.scalar(select(func.count(inbox.Job.id)).where(inbox.Job.key.like("%:catchup"))) == 3


@pytest.mark.asyncio
async def test_receipt_persisted_before_inbox_cleanup(db):
    user, row, job = await opening(db)
    db.add(inbox.Delivery(job_id=job.id,subscription_id=1,session_id=2,user_id=11,
                          status="accepted",next_attempt_at=NOW,received_at=NOW))
    await db.commit()
    assert await inbox.sync(db,user) == []
    assert await db.scalar(select(func.count(inbox.Alert.id)).where(inbox.Alert.user_id==11)) == 0


@pytest.mark.asyncio
async def test_closed_reminder_is_labeled_as_history(db):
    user,row,job = await opening(db)
    (await db.get(start.Period,1)).status=start.Status.closed
    await inbox.remember(db, "dispatch:evaluation:11:old:reminder", "reminder", [(11,1)], period_ids=[1])
    await db.commit()
    items=await inbox.sync(db,user)
    assert len(items)==2 and all(r["historical"] for r in items)
    alert=await db.scalar(select(inbox.Alert).where(inbox.Alert.kind=="reminder"))
    task=await db.scalar(select(inbox.Job).where(inbox.Job.key==alert.retry_key))
    assert "نیازی به اقدام نیست" in task.body


@pytest.mark.asyncio
async def test_prior_login_uses_standard_dispatch_only(db):
    from sqlalchemy import update
    await db.execute(update(start.User).values(last_login_at=NOW - timedelta(days=1)))
    await start.publish_due(db, NOW)
    assert not await db.scalar(select(inbox.Alert))
    jobs = list(await db.scalars(select(inbox.Job)))
    assert len(jobs) == 2 and all(job.url == f"/notices/{job.notice_id}" for job in jobs)


@pytest.mark.asyncio
async def test_silent_endpoint_requeues_without_banner(db):
    from app.api.v1.endpoints.evaluation_process import sync_alerts
    user, row, job = await opening(db)
    job.status = "expired"
    await db.commit()
    assert await sync_alerts(db, user) == []
    assert row.retry_key
