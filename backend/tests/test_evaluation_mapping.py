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
from app.models.evaluation_process import Evaluation, EvaluationStatus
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
              m.EvaluationPeriod, m.Form, m.Member, m.Rule, m.Assignment, Evaluation]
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


async def delegated(db):
    head = person(5, None)
    head.site_id = 2
    db.add_all([head, m.Manager(id=1, site_id=2, employee_id=5),
                m.Managed(manager_id=1, target_employee_id=1),
                Exempt(site_id=2, employee_id=5, scope="target_only")])
    await db.commit()
    await m.save_rules(db, 1, {"p:1:c:42": 1, "p:2:c:42": 2})


@pytest.mark.asyncio
async def test_cross_site_owner_periods_and_report(db):
    from app.services.evaluation_reports_service import EvaluationReportsService
    await delegated(db)
    home = await m.mapping(db, 1, preview=True)
    assert {e["id"] for e in home} == {2, 3}
    assert next(e for e in home if e["id"] == 2)["reviewers"] == [1]
    incoming = next(e for e in await m.mapping(db, 2, preview=True) if e["id"] == 1)
    assert incoming["incoming"] and incoming["key"] is None and not incoming["exempt"]
    with pytest.raises(HTTPException):
        await m.create_with_members(db, dict(dates(), site_id=2), None)
    with pytest.raises(HTTPException):
        await m.save_rules(db, 2, {"e:1": 2})
    await m.save_rules(db, 2, {"e:1": 3})
    period = await m.create_with_members(db, dict(dates(), site_id=None), None)
    assignments = list(await db.scalars(select(m.Assignment)))
    assert {(a.evaluator_employee_id,a.target_employee_id,a.form_id) for a in assignments} == {(5,1,3),(1,2,1)}
    assert len(assignments) == 2
    a = next(a for a in assignments if a.target_employee_id == 1)
    db.add(Evaluation(assignment_id=a.id, total_score=85, status=EvaluationStatus.submitted,
        evaluator_name_snapshot="a", evaluator_personnel_code_snapshot="5",
        target_name_snapshot="b", target_personnel_code_snapshot="1", site_name_snapshot="a",
        form_title_snapshot="x", period_title_snapshot="p"))
    await db.delete(await db.scalar(select(m.Managed)))
    await db.commit()
    reports = EvaluationReportsService(db)
    assert (await reports.get_site_period_report(2, period.id))["overall_average_score"] == 85
    assert (await reports.get_site_period_report(1, period.id))["overall_average_score"] is None
    assert (await reports.get_employee_trend(2,"1"))["personnel_code"] == "1"


@pytest.mark.asyncio
async def test_exempt_only_here(db):
    from types import SimpleNamespace
    from app.services import evaluation_exemption_service as ex
    await delegated(db)
    user = SimpleNamespace(id=1)
    with pytest.raises(ex.EvaluationExemptionError):
        await ex.add_exemption(db, 2, 3, None, user)
    await m.save_rules(db, 2, {"e:1": 3})
    await m.create_with_members(db, dict(dates(), site_id=None), None)
    assert (await ex.add_exemption(db, 2, 1, None, user))["pending_count"] == 1
    assert (await ex.add_exemption(db, 1, 1, None, user, "full"))["pending_count"] == 1
    await ex.remove_pending(db, 2, 1)
    assert list(await db.scalars(select(m.Assignment.target_employee_id))) == [2]
    await ex.remove_exemption(db, 2, 1)
    assert next(e for e in await m.mapping(db, 2, preview=True) if e["id"]==1)["reviewers"] == [5]
    assert next(e for e in await m.mapping(db, 1, preview=True) if e["id"]==2)["reviewers"] == []


def test_foreign_boundary_only():
    from app.services.my_staff_service import boundary_managers
    sections = [dict(SecNo=str(i), ManagerEmpNo=str(i+100)) for i in range(1,6)]
    parents = {"1":"2","2":"3","3":"4","4":None,"5":"5"}
    assert boundary_managers(parents,{"4"},{"1":10,"2":20,"5":30},sections)=={(20,"2","102")}


@pytest.mark.asyncio
async def test_shared_source_employee_ambiguity(db,monkeypatch):
    from app.services import leave_request_service as leave
    from unittest.mock import AsyncMock
    monkeypatch.setattr(leave.LeaveRequestService, "_same_source_site_ids", AsyncMock(return_value=[1,2]))
    assert (await leave.unique_source_employee(db, 2, 1)).id == 1
    duplicate = person(6,None)
    duplicate.site_id,duplicate.personnel_code = 2,"1"
    db.add(duplicate)
    await db.commit()
    with pytest.raises(leave.LeaveRequestError):
        await leave.unique_source_employee(db,2,1)


@pytest.mark.asyncio
async def test_unit_manager_for_loans_and_advances(db, monkeypatch):
    from unittest.mock import AsyncMock
    from app.services import leave_request_service as leave
    from app.services.advance_service import AdvanceService
    from app.services.loan_service import LoanService

    await delegated(db)
    monkeypatch.setattr(leave.LeaveRequestService, "_same_source_site_ids", AsyncMock(return_value=[1, 2]))
    monkeypatch.setattr(leave.LeaveRequestService, "_get_mapping_and_connection", AsyncMock(return_value=(None, None)))
    monkeypatch.setattr(leave, "_resolve_manager_emp_no_sync", lambda *args: 5)
    requester = await db.get(m.E, 1)
    assert await LoanService(db).resolve_unit_manager(requester) == 5
    assert await AdvanceService(db)._loans.resolve_unit_manager(requester) == 5


@pytest.mark.asyncio
async def test_foreign_manager_only_in_list_and_report(db, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.services import my_staff_service as staff
    from app.api.v1.endpoints import monthly_attendance as api
    await delegated(db)
    user = SimpleNamespace(employee_id=5)
    monkeypatch.setattr(staff, "_kara_sections", AsyncMock(return_value=[]))
    monkeypatch.setattr(staff, "supervised_roots", AsyncMock(return_value=({"hq"}, {"d":"hq","w":"d"})))
    monkeypatch.setattr(staff, "foreign_heads", AsyncMock(return_value={(1, "d", "1")}))
    assert [r.id for r in await staff.list_my_staff(db, user)] == [1]
    monkeypatch.setattr(api, "_check_gate", AsyncMock())
    monkeypatch.setattr(api, "build_report_for_employee", AsyncMock(return_value="ok"))
    assert await api.my_staff_report(1, db=db, current_user=user) == "ok"
    with pytest.raises(HTTPException) as exc:
        await api.my_staff_report(2, db=db, current_user=user)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [True, False])
async def test_cross_site_decision_rechecks_request_before_write(db, monkeypatch, changed):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.services import leave_request_service as leave

    await delegated(db)
    service = leave.LeaveRequestService(db)
    monkeypatch.setattr(leave.LeaveRequestService, "_same_source_site_ids", AsyncMock(return_value=[2, 1]))
    maps = {i: SimpleNamespace(table_name="Requests", request_id_column="ID", site_id=i) for i in [1,2]}
    conn = SimpleNamespace(db_type=leave.DbType.mssql)
    monkeypatch.setattr(service, "_get_mapping_and_connection", AsyncMock(side_effect=lambda sid, **kw: (maps[sid], conn)))
    calls = []
    def fetch(conn, mapping, sql, params):
        calls.append(mapping.site_id)
        return [dict(RequestId=10, EmpNo=1, CurEmpNo=5, IsFinalApproved=None,
                     CardNo=4 if changed and mapping.site_id == 1 else 3)]
    monkeypatch.setattr(leave, "_select_requests_sync", fetch)
    class StopBeforeWrite(Exception):
        pass
    context = AsyncMock(side_effect=StopBeforeWrite)
    monkeypatch.setattr(service, "_get_forgotten_context", context)
    with pytest.raises(leave.LeaveRequestError if changed else StopBeforeWrite):
        await service.decide_request(2, 10, await db.get(m.E, 5), True, "")
    assert calls == [2, 1]
    if changed:
        context.assert_not_awaited()
    else:
        context.assert_awaited_once_with(1)


@pytest.mark.asyncio
async def test_supervisor_does_not_inherit_other_site_manager_work(db):
    from app.services.evaluation_process_service import EvaluationProcessService
    await delegated(db)
    db.add(m.D(id=3, site_id=2, name="مدیریت", code="h"))
    db.add(m.Lead(department_id=3, employee_id=5))
    boss = person(6,3)
    boss.site_id = 2
    db.add_all([boss, m.Supervisor(department_id=3,employee_id=6)])
    await db.commit()
    service = EvaluationProcessService(db)
    assert not await service._is_supervisor_of_evaluator(5,6,1)
    assert await service._is_supervisor_of_evaluator(5,6,6)
    assert await service.get_shift_lead_evaluations(6) == []


@pytest.mark.asyncio
async def test_leave_push_to_foreign_account_only(db,monkeypatch):
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock
    from app.services import leave_request_service as leave, push_dispatch
    from app.db import session
    await delegated(db)
    db.add(User(id=51,username="reviewer",password_hash="unused",employee_id=5))
    await db.commit()
    @asynccontextmanager
    async def factory():
        yield db
    enqueue = AsyncMock()
    monkeypatch.setattr(leave.LeaveRequestService, "_same_source_site_ids", AsyncMock(return_value=[1,2]))
    monkeypatch.setattr(session, "AsyncSessionLocal", factory)
    monkeypatch.setattr(push_dispatch, "enqueue_event_push", enqueue)
    await leave._schedule_push(1,5,"/leave-requests","test",request_id=7)
    assert enqueue.await_args.args[1] == {51}
