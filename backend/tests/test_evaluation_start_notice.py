"""Opening announcements: membership, local calendar, editable text and atomic retries."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.db.session import Base
from app.models.push_dispatch import PushDispatchJob, EvaluationAlert
from app.models.notice_read import NoticeRead
from app.models.evaluation_process import Evaluation
from app.models.push_dispatch import PushDispatchDelivery
from app.models.system_setting import SystemSetting
from app.services import evaluation_start_notice as start

NOW = datetime(2026, 3, 21, 20, 45, tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def db():
    pytest.importorskip("aiosqlite")
    engine = create_async_engine("sqlite+aiosqlite://")
    models = [start.User, start.Employee, start.Period, start.Assignment, start.Notice,
              start.NoticeTarget, SystemSetting, PushDispatchJob, EvaluationAlert, Evaluation, NoticeRead, PushDispatchDelivery]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=[m.__table__ for m in models]))
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        session.add(start.User(id=1, username="hr", password_hash="dummy", is_superuser=True))
        session.add(start.Period(id=1, title="بهار", start_date=NOW, end_date=NOW+timedelta(days=2),
                                 status=start.Status.scheduled))
        for i in range(1, 7):
            session.add(start.Employee(id=i, site_id=1, personnel_code=str(i), first_name="الف",
                                       last_name="ب", is_enabled=i != 6))
        session.add_all(start.User(id=i+10, username=f"user{i}", employee_id=i, password_hash="dummy")
                        for i in range(1,7))
        for reviewer, person, form in [(1,3,1), (1,4,1), (1,4,2), (2,4,1), (5,4,1), (6,3,1)]:
            session.add(start.Assignment(period_id=1, evaluator_employee_id=reviewer,
                                         target_employee_id=person, form_id=form))
        await session.commit()
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_release_time_and_distinct_recipients(db):
    assert not await start.publish_due(db, NOW - timedelta(seconds=1))
    assert await start.publish_due(db, NOW) == 3
    assert not await start.publish_due(db, NOW)
    assert (await db.get(start.Period, 1)).status == start.Status.active
    rows = dict((await db.execute(select(start.NoticeTarget.target_id, start.Notice.body)
                                  .join(start.Notice, start.NoticeTarget.notice_id == start.Notice.id))).all())
    assert set(rows) == {1, 2, 5}
    assert set(await db.scalars(select(EvaluationAlert.user_id))) == {11,12,15}
    assert "۲ نفر" in rows[1] and "۱ نفر" in rows[2] and rows[2] == rows[5]
    assert "۱۴۰۵/۰۱/۰۲ ساعت ۰۰:۱۵" in rows[1] and "۱۴۰۵/۰۱/۰۴" in rows[1]
    assert "فقط یک بار" in rows[1] and start.LINK in rows[1]
    assert all("](/my-performance?tab=personnel)" in body for body in rows.values())
    jobs = list(await db.scalars(select(PushDispatchJob)))
    assert len(jobs) == 2 and all(job.url == f"/notices/{job.notice_id}" for job in jobs)


@pytest.mark.asyncio
async def test_custom_templates_and_atomic_retry(db, monkeypatch):
    await start.templates.save_templates(db, "evaluation", None, {
        "evaluation.start_title": "دوره {period}", "evaluation.start_body": "تعداد {count} تا {end}"
    })
    with monkeypatch.context() as ctx:
        ctx.setattr(start, "enqueue_notice_push", AsyncMock(side_effect=RuntimeError("queue failure")))
        with pytest.raises(RuntimeError):
            await start.publish_due(db, NOW)
    await db.rollback()
    assert not await db.scalar(select(func.count(start.Notice.id)))
    assert await start.publish_due(db, NOW) == 3
    notice = await db.scalar(select(start.Notice))
    assert notice.title == "دوره بهار" and notice.body.startswith("تعداد ")
    assert "۱۴۰۵/۰۱/۰۴" in notice.body and start.LINK in notice.body


@pytest.mark.asyncio
async def test_closed_disabled_expired_and_empty(db):
    p = await db.get(start.Period, 1)
    for status in (start.Status.closed, start.Status.archived, start.Status.draft):
        p.status = status
        await db.commit()
        assert not await start.publish_due(db, NOW)
    p.status = start.Status.active
    for key in ("is_disabled", "incomplete_closed"):
        setattr(p, key, True)
        await db.commit()
        assert not await start.publish_due(db, NOW)
        setattr(p, key, False)
    await db.commit()
    assert not await start.publish_due(db, NOW + timedelta(days=2))
    await db.execute(start.Assignment.__table__.delete())
    await db.commit()
    assert not await start.publish_due(db, NOW)
    assert not await db.scalar(select(func.count(start.Notice.id)))
