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
from app.models.loan import LoanServiceOverride
from app.models.site import Site
from app.models.user import User
from app.services import advance_service, business_push, notification_templates
from app.services.advance_service import AdvanceError, AdvanceService


@pytest_asyncio.fixture
async def setup(monkeypatch):
    pytest.importorskip("aiosqlite")
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [Employee, Department, User, Site, AdvanceSettings, AdvanceRequest, AdvanceRequestEvent,
              AdvanceTier, AdvanceGroupMember, BankDefinition, LoanServiceOverride]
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
