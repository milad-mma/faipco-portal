"""Re-usable position mappings, personnel exceptions and immutable monthly membership."""
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.db.session import Base
from app.models.evaluation import EvaluationExemption as Exempt
from app.models.user import User
from app.services import evaluation_mapping as m
from app.services.evaluation_assignment_service import EvaluationAssignmentService, EvaluationAssignmentError
from app.services.evaluation_form_service import EvaluationFormService, EvaluationFormError
from app.services.evaluation_period_service import EvaluationPeriodService, EvaluationPeriodError


def person(eid, dept=1, **kw):
    return m.E(id=eid, site_id=1, personnel_code=str(eid), first_name="نام", last_name="تست",
               department_id=dept, position_code="42", position_title="اپراتور", **kw)


def dates():
    now = datetime.now(timezone.utc)
    return dict(title="آزمون", start_date=now+timedelta(days=1), end_date=now+timedelta(days=4), site_id=1)


@pytest_asyncio.fixture
async def db():
    pytest.importorskip("aiosqlite")
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [User, m.Site, m.D, m.E, m.Manager, m.Managed, m.Supervisor, m.Lead, m.Shift, Exempt,
              m.EvaluationPeriod, m.Form, m.Member, m.Rule, m.Assignment]
    async with engine.begin() as c:
        await c.run_sync(lambda conn: Base.metadata.create_all(conn, tables=[t.__table__ for t in tables]))
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        session.add_all([
            m.Site(id=1, name="الف", code="a"), m.Site(id=2, name="ب", code="b"),
            m.D(id=1, site_id=1, name="تولید", code="d"), m.D(id=2, site_id=1, name="انبار", code="w"),
            person(1), person(2, is_enabled=False), person(3, 2), person(4, is_active=False),
            m.Supervisor(department_id=1, employee_id=1), Exempt(site_id=1, employee_id=1, scope="target_only"),
            m.Form(id=1, title="عمومی", status=m.EvaluationFormStatus.active),
            m.Form(id=2, title="محلی", site_id=1, status=m.EvaluationFormStatus.active),
            m.Form(id=3, title="دیگر", site_id=2, status=m.EvaluationFormStatus.active),
        ])
        await session.commit()
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_missing_form_and_inactive_override_block_whole_period(db):
    await m.save_rules(db, 1, {"p:1:c:42": 1})
    with pytest.raises(HTTPException) as exc:
        await m.create_with_members(db, dates(), None)
    assert exc.value.status_code == 409
    assert await db.scalar(select(func.count(m.EvaluationPeriod.id))) == 0
    with pytest.raises(HTTPException):
        await m.save_rules(db, 1, {"e:3": 3})
    await m.save_rules(db, 1, {"p:2:c:42": 1, "e:3": 2})
    await EvaluationFormService(db).update_form_status(2, "inactive")
    with pytest.raises(HTTPException):
        await m.create_with_members(db, dates(), None)
    await m.save_rules(db, 1, {"e:3": None})
    period = await m.create_with_members(db, dates(), None)
    assert period.fixed_roster and period.assignments_total == 1


@pytest.mark.asyncio
async def test_period_stable_after_transfer_hire_form_change_and_late_reviewer(db):
    await m.save_rules(db, 1, {"p:1:c:42": 1, "p:2:c:42": 2, "e:2": 2})
    svc = EvaluationPeriodService(db)
    first = await svc.create_period(dates(), None)
    assert first.status == m.EvaluationPeriodStatus.scheduled
    assert dict((await db.execute(select(m.Member.employee_id, m.Member.form_id))).all()) == {2:2, 3:2}
    assert (await db.scalar(select(m.Assignment))).target_employee_id == 2
    assert (await db.scalar(select(m.Assignment))).form_id == 2
    with pytest.raises(EvaluationAssignmentError):
        await EvaluationAssignmentService(db).generate_assignments(first.id, 1)
    with pytest.raises(EvaluationPeriodError):
        await svc.update_period(first.id, {"site_id":2})
    with pytest.raises(EvaluationFormError):
        await EvaluationFormService(db).update_form_status(2, "draft")
    e = await db.get(m.E,2)
    e.department_id = 2
    e.position_title = "عنوان جدید"
    db.add_all([person(5), m.Supervisor(department_id=2, employee_id=1)])
    await db.commit()
    await m.save_rules(db, 1, {"p:2:c:42":1})
    assert (await m.fill_missing(db,first.id))["created"] == 1
    assert (await m.fill_missing(db,first.id))["created"] == 0
    assert dict((await db.execute(select(m.Assignment.target_employee_id, m.Assignment.form_id))).all()) == {2:2,3:2}
    second = await svc.create_period(dates(), None)
    assert dict((await db.execute(select(m.Member.employee_id,m.Member.form_id).where(
        m.Member.period_id==second.id))).all()) == {2:2, 3:1, 5:1}
    await m.save_rules(db, 1, {"e:2":None})
    third = await svc.create_period(dates(),None)
    assert (await db.get(m.Member,(third.id,2))).form_id == 1
    assert (await db.get(m.Member,(first.id,2))).form_id == 2


@pytest.mark.asyncio
async def test_manager_priority_shift_and_multiple_reviewers(db):
    db.add_all([person(5),person(6), m.Lead(id=1,department_id=1,employee_id=5),
                m.Shift(shift_lead_id=1,employee_id=2),
                m.Manager(id=1,site_id=1,employee_id=6), m.Manager(id=2,site_id=1,employee_id=1),
                m.Managed(manager_id=1,target_employee_id=3),m.Managed(manager_id=2,target_employee_id=3)])
    await db.commit()
    await m.save_rules(db,1,{"p:1:c:42":1,"p:2:c:42":2})
    rows = {r["id"]: r for r in await m.mapping(db,1,preview=True)}
    assert rows[2]["reviewers"] == [5] and rows[5]["reviewers"] == [1]
    assert rows[3]["reviewers"] == [1,6]
    await m.create_with_members(db,dates(),None)
    assert list(await db.scalars(select(m.Assignment.form_id).where(m.Assignment.target_employee_id==3))) == [2,2]


@pytest.mark.asyncio
async def test_first_position_sync_and_normalization(db):
    key = m.position_key(1, None, " تكنيسين  برق ")
    assert key == m.position_key(1, None, "تکنیسین برق")
    old = m.position_key(1, None, "اپراتور")
    db.add(m.Rule(site_id=1, key=old, form_id=2, label="تولید"))
    await db.commit()
    await m.promote_position_keys(db,1,{old})
    await db.commit()
    assert (await db.get(m.Rule,(1,"p:1:c:42"))).form_id == 2


@pytest.mark.asyncio
async def test_site_permission_immutable_schedule_and_legacy_period(db, monkeypatch):
    from app.api.v1.endpoints import evaluation_periods as api
    from app.core import site_permission_deps
    from app.services.evaluation_process_service import EvaluationProcessService, EvaluationProcessError
    from unittest.mock import AsyncMock

    user = User(id=10, is_superuser=False)
    monkeypatch.setattr(site_permission_deps, "get_sites_with_permission", AsyncMock(return_value={2}))
    with pytest.raises(HTTPException) as exc:
        await api.form_rules(1, db, user)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException):
        await api.readiness(None, db, user)
    old = m.EvaluationPeriod(**dates())
    db.add(old)
    await db.commit()
    await m.save_rules(db, 1, {"p:1:c:42": 1, "p:2:c:42": 2})
    period = await m.create_with_members(db, dates(), None)
    assert not old.fixed_roster
    assert not await db.scalar(select(m.Member.employee_id).where(m.Member.period_id == old.id))
    with pytest.raises(EvaluationProcessError):
        await EvaluationProcessService(db)._ensure_period_enabled(period.id)
