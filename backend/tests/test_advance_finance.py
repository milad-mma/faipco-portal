"""Run the financial advance flow with real persistence and a captured push queue."""
import io
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException
from openpyxl import load_workbook
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.api.v1.endpoints import advances as api
from app.db.session import Base
from app.models.advance import AdvanceRequest, AdvanceRequestEvent, AdvanceSettings, AdvanceTier, AdvanceGroupMember
from app.models.bank_account import BankDefinition
from app.models.employee import Employee, Department
from app.models.loan import LoanServiceOverride, LoanRequest, LoanSiteSettings
from app.models.site import Site
from app.models.user import User
from app.services import advance_service, business_push, notification_templates
from app.services.advance_service import AdvanceError, AdvanceService


@pytest_asyncio.fixture
async def setup(monkeypatch):
    pytest.importorskip("aiosqlite")
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [Employee, Department, User, Site, AdvanceSettings, AdvanceRequest, AdvanceRequestEvent,
              AdvanceTier, AdvanceGroupMember, BankDefinition, LoanServiceOverride, LoanRequest, LoanSiteSettings]
    async with engine.begin() as c:
        await c.run_sync(lambda conn: Base.metadata.create_all(conn, tables=[t.__table__ for t in tables]))
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        emp = Employee(id=1, site_id=1, first_name="علی", last_name="الف", personnel_code="900", hire_date_jalali="1405/07/02")
        user = User(id=8, username="finance", password_hash="dummy")
        db.add_all([emp, user, Site(id=1, name="A", code="a"),
                    AdvanceSettings(site_id=1, is_enabled=True, max_per_month=1, window_from_day=24,
                                    window_to_day=28, amount_step=100000)])
        await db.commit()
        pushes = []

        async def capture(session, batch):
            await session.flush()
            for req, event, recipients, url, sid, key, values in batch:
                assert recipients == {1} and event.id and req.id and sid == 1
                body = notification_templates.fill(notification_templates.TEMPLATES["advance"][key]["default"], **values)
                assert "{" not in body
                pushes.append((key, body))

        monkeypatch.setattr(business_push, "queue_workflow_pushes", capture)
        monkeypatch.setattr(advance_service, "get_current_jalali_date", lambda: (1405, 7, 3))
        svc = AdvanceService(db)
        monkeypatch.setattr(svc, "employee_group", AsyncMock(return_value="staff"))
        yield svc, user, emp, pushes
    await engine.dispose()


@pytest.mark.asyncio
async def test_manual_exceeds_quota_without_changing_employee_rules(setup):
    svc, user, emp, pushes = setup
    assert not (await svc.my_overview(emp))["can_submit"]
    with pytest.raises(AdvanceError):
        await svc.finance_create(2, user, 1, "1405/07", 13, None)
    first = await svc.finance_create(1, user, 1, "1405/07", 13, "test")
    assert first["manual"] and first["status"] == "approved" and first["paid_date"] is None
    assert [s["key"] for s in first["steps"]] == ["finance"]
    warning = await svc.finance_create(1, user, 1, "1405/07", 17, None)
    assert warning == {"open_request_id": first["id"]} and len(pushes) == 1
    second = await svc.finance_create(1, user, 1, "1405/07", 17, None, first["id"])
    assert second["id"] != first["id"] and len(pushes) == 2
    assert (await svc.my_overview(emp))["remaining_count"] == 0
    assert await svc._month_count(1, "1405/07") == 2
    assert await svc._month_count(1, "1405/08") == 0
    with pytest.raises(AdvanceError):
        await svc.submit(emp, user, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["in_review", "waiting_finance", "approved"])
async def test_edit_workflow_preserves_approvals_and_export(setup, stage):
    svc, user, emp, pushes = setup
    req = AdvanceRequest(employee_id=1,site_id=1,amount=30,status=stage,request_month="1405/07",
                         steps=["unit_manager","site_manager","finance"],step_index=1,
                         current_approver_employee_id=1 if stage=="in_review" else None, events=[])
    svc.db.add(req)
    await svc.db.commit()
    rid = req.id
    with pytest.raises(AdvanceError):
        await svc.finance_change_amount(2,user,rid,14,30,"wrong site")
    with pytest.raises(AdvanceError):
        await svc.finance_change_amount(1,user,rid,14,30," ")
    result = await svc.finance_change_amount(1,user,rid,11,30,"اصلاح")
    assert result["status"] == stage and req.step_index == 1 and not result["manual"]
    assert result["events"][-1]["previous_amount"] == "30"
    assert pushes[-1][0] == "advance.amount_changed" and "30" in pushes[-1][1]
    with pytest.raises(AdvanceError):
        await svc.finance_change_amount(1,user,rid,91,30,"stale")
    updated = await svc.finance_change_amount(1,user,rid,2**63-1,11,"=note")
    assert updated["original_amount"] == "30" and updated["amount"] == str(2**63-1)
    book = load_workbook(io.BytesIO(await svc.export_xlsx(1,None,None,None)))
    assert book.active["I2"].value == str(2**63-1) and book.active["P2"].value == 30
    assert book.worksheets[1].max_row == 3 and book.worksheets[1]["I3"].data_type == "s"
    if stage == "approved":
        assert (await svc.finance_pay(1,user,[rid],None,None,{rid:11}))["failed"]
        assert (await svc.finance_pay(1,user,[rid],None,None,{rid:2**63-1}))["done"] == [rid]


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["paid", "cancelled", "rejected"])
async def test_closed_requests(setup, stage):
    svc, user, _, _ = setup
    req = AdvanceRequest(employee_id=1, site_id=1, amount=30, status=stage, request_month="1405/07")
    svc.db.add(req)
    await svc.db.commit()
    with pytest.raises(AdvanceError):
        await svc.finance_change_amount(1,user,req.id,17,30,"reason")


@pytest.mark.asyncio
async def test_only_scoped_finance(monkeypatch):
    monkeypatch.setattr(api, "_access", AsyncMock(return_value={"advances.policy": None, "advances.finance": {1}}))
    with pytest.raises(HTTPException) as denied:
        await api.manual_advance(2, api.ManualAdvanceIn(employee_id=1,request_month="1405/07",amount="51"),None,None)
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException):
        await api.change_advance_amount(2, 1, api.ChangeAdvanceAmountIn(amount="11",expected_amount="51",note="test"),None,None)


@pytest.mark.parametrize("amount", [0,-3,True,"2.5",1.5,2**63])
def test_invalid_amount(amount):
    with pytest.raises(ValidationError):
        api.ManualAdvanceIn(employee_id=1,request_month="1405/08",amount=amount)


@pytest.mark.asyncio
async def test_personal_pages_bound_queries_and_isolate_inbox(setup, monkeypatch):
    from sqlalchemy import event

    svc, _, emp, _ = setup
    monkeypatch.setattr(svc, "_approval_condition", AsyncMock(return_value=(
        AdvanceRequest.current_approver_employee_id == emp.id, {}
    )))
    svc.db.add_all([
        AdvanceRequest(id=i, employee_id=1, site_id=1, request_month="1405/07", amount=i,
                       status="approved", events=[AdvanceRequestEvent(action="manual")])
        for i in range(1, 28)
    ])
    svc.db.add(AdvanceRequest(id=28, employee_id=2, site_id=1, request_month="1405/07",
                              amount=42, status="in_review", current_approver_employee_id=1))
    await svc.db.commit()
    queries = []
    event.listen(svc.db.bind.sync_engine, "before_cursor_execute", lambda *args: queries.append(args[2]))
    first = await svc.my_overview(emp, include_access=True)
    assert first["can_approve"] and first["inbox_count"] == 1
    assert first["total"] == 27 and first["remaining_count"] == 0
    assert [r["id"] for r in first["requests"]] == list(range(27, 17, -1))
    assert len(queries) <= 7
    queries.clear()
    last = await svc.my_history(emp.id, 3, 10)
    assert last["total"] == 27 and [r["id"] for r in last["requests"]] == list(range(7, 0, -1))
    assert all(r["manual"] for r in last["requests"])
    assert len(queries) == 3
    assert await svc.my_history(emp.id, 12, 10) == last
    empty = await svc.my_history(3, 1, 10)
    assert empty == {"page": 1, "page_size": 10, "total": 0, "requests": []}


@pytest.mark.asyncio
async def test_admin_sites_bulk_queries_and_approver_validity(setup):
    from sqlalchemy import event

    svc, user, emp, _ = setup
    user.employee_id = emp.id
    emp.is_enabled = emp.is_active = True
    svc.db.add_all([Site(id=i, name=str(i), code=str(i)) for i in range(2, 12)])
    svc.db.add(AdvanceGroupMember(site_id=2, employee_id=1, group="staff"))
    for approver in [None, 1, 888]:
        svc.db.add(AdvanceRequest(employee_id=2, site_id=2, amount=1, request_month="1405/07",
                                  steps=["unit_manager"], status="in_review", current_approver_employee_id=approver))
    await svc.db.commit()
    queries = []
    event.listen(svc.db.bind.sync_engine, "before_cursor_execute", lambda *args: queries.append(args[2]))
    result = await svc.admin_sites(set(range(1, 11)))
    assert len(queries) <= 6
    assert len(result) == 10 and result[1]["members"] == await svc.members(2)
    assert result[1]["stuck_count"] == await svc.stuck_count(2) == 2
    assert result[0]["stuck_count"] == 0


@pytest.mark.asyncio
async def test_loan_site_counts_keep_only_personal_approval_steps(setup):
    svc, _, _, _ = setup
    for step in ["hr", "site_manager", "finance"]:
        svc.db.add(LoanRequest(site_id=1, employee_id=1, type_title="loan", amount_requested=1,
                               steps=[step], status="in_review"))
    await svc.db.commit()
    sites = await svc._loans.admin_sites({1})
    assert sites[0]["stuck_count"] == await svc._loans.stuck_count(1) == 2


@pytest.mark.asyncio
async def test_site_options_respect_scope_and_legacy_response(setup, monkeypatch):
    from app.api.v1.endpoints import sites

    svc, user, _, _ = setup
    svc.db.add(Site(id=2, name="B", code="b"))
    await svc.db.commit()
    scope = AsyncMock(return_value=None)
    monkeypatch.setattr(sites, "get_sites_with_permission", scope)
    options = sites.my_accessible_sites
    assert await options("x", svc.db, user) == {"unrestricted": True, "sites": []}
    for allowed, expected in [(None, {1, 2}), ({2}, {2}), (set(), set())]:
        scope.return_value = allowed
        data = await options("x", svc.db, user, include_unrestricted_sites=True)
        assert {s.id for s in data["sites"]} == expected
        assert data["unrestricted"] == (allowed is None)
