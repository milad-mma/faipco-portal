"""Policy boundaries, history, archived evidence and repeatable notifications."""

from datetime import timedelta
from io import BytesIO
from unittest.mock import AsyncMock

from fastapi import HTTPException
from openpyxl import load_workbook
import pytest
import pytest_asyncio
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.api.v1.endpoints import insurance as api
from app.db.session import Base
from app.models.employee import Employee, Department
from app.models.insurance import (
    InsuranceContract as Contract,
    InsuranceRegistration as Registration,
    InsuranceMember as Member,
    InsuranceDocument as Document,
    InsuranceSiteSetting,
    InsuranceRegistrationGrant as Grant,
    InsuranceActivity as Activity,
)
from app.models.site import Site
from app.models.user import User
from app.models.system_setting import SystemSetting
from app.schemas.insurance import ContractIn, InsuranceAction, InsuranceRegistrationIn
from app.services import insurance_periods as p
from app.services.insurance_service import InsuranceService, InsuranceDisabledError
from app.core.insurance_rules import DEFAULT_RATE_TABLE


def dt(days):
    return p.jalali(p.today() + timedelta(days=days))


def policy(**kw):
    values = dict(
        title="نمونه",
        insurer="بیمه ایران",
        sites=[1],
        opens=dt(-2),
        closes=dt(10),
        start=dt(1),
        end=dt(364),
        unit="days",
        wait=0,
        days=7,
        rate_table=DEFAULT_RATE_TABLE,
        notes=[],
        template="iran",
    )
    return ContractIn(**{**values, **kw})


def form(**kw):
    return InsuranceRegistrationIn(
        **{
            **dict(
                father_name="علی",
                birth_certificate_no="123",
                mobile_number="09121234567",
                marital_status=3,
                insurance_no="1234567890",
                bank_code=16,
                account_number="1",
                sheba="IR123456789012345678901234",
                account_type=1,
                account_owner="x",
                account_owner_national_id="0499370899",
            ),
            **kw,
        }
    )


@pytest_asyncio.fixture
async def env(monkeypatch):
    pytest.importorskip("aiosqlite")
    engine = create_async_engine("sqlite+aiosqlite://")
    types = [
        Site,
        User,
        Employee,
        Department,
        Contract,
        Registration,
        Member,
        Document,
        Grant,
        Activity,
        InsuranceSiteSetting,
        SystemSetting,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=[t.__table__ for t in types]))
    monkeypatch.setattr(p, "notify", AsyncMock())
    monkeypatch.setattr(p, "inform_hr", AsyncMock())
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        emp = Employee(
            id=1,
            site_id=1,
            first_name="رضا",
            last_name="نمونه",
            gender=1,
            personnel_code="010",
            national_code="0499370899",
            birth_date_jalali="1370/05/21",
            hire_date_jalali=dt(-365),
        )
        user = User(id=1, username="hr", password_hash="dummy", is_superuser=True)
        db.add_all(
            [
                emp,
                user,
                Site(id=1, name="a", code="a"),
                Site(id=2, name="b", code="b"),
                Contract(id=1, title="اولیه", config={"sites": [], "template": "iran", "insurer": "بیمه ایران"}),
            ]
        )
        await db.commit()
        yield db, emp, user
    await engine.dispose()


def test_calendar_month_and_days():
    assert p.jalali(p.eligible_on("14050631", dict(unit="months", wait=1))) == "1405/07/30"
    assert p.jalali(p.eligible_on("1405/06/31", dict(unit="days", wait=31))) == "1405/08/01"
    assert p.eligible_on(None, dict(unit="days", wait=1)) is None


@pytest.mark.asyncio
async def test_periods_and_scopes(env):
    db, emp, user = env
    svc = InsuranceService(db)
    with pytest.raises(HTTPException) as err:
        await p.create_policy(svc, policy(sites=[2]), {1}, user)
    assert err.value.status_code == 403
    cid = (await p.create_policy(svc, policy(), {1}, user))["id"]
    assert await api.policy_scope(db, cid, {2}) == set()
    with pytest.raises(HTTPException):
        await p.create_policy(svc, policy(), None, user)
    await p.create_policy(svc, policy(sites=[2]), None, user)
    assert not await InsuranceService(db, 1).can_register(emp)
    assert await InsuranceService(db, cid).can_register(emp)
    with pytest.raises(InsuranceDisabledError):
        await InsuranceService(db, 1).save(emp, form())


@pytest.mark.asyncio
async def test_renewal_preserves_documents_and_iran_codes(env):
    db, emp, user = env
    old = InsuranceService(db, 1)
    member = dict(
        member_type="father",
        first_name="نمونه",
        father_name="رضا",
        last_name="الف",
        birth_certificate_no="6",
        birth_date="1330/01/01",
        national_id="0013542419",
        marital_status=3,
        kafala_status="no",
    )
    r = await old.save(emp, form(members=[member]))
    db.add(
        Document(
            member_id=r.members[0].id,
            file_name="a.pdf",
            data=b"test",
            size_bytes=4,
            content_type="application/pdf",
        )
    )
    await db.commit()
    r = await old.get_registration(emp.id)
    original = r.members[0].document.id
    member.update(kafala_status="yes", document_id=original)
    await old.save(emp, form(members=[member]))
    prior = list(load_workbook(BytesIO(await old.export_xlsx({1}))).active.values)
    assert len(prior[0]) == 31 and prior[1][:7] == ("3", "144", "23", "1", "5", "12", "9999999")
    assert prior[2][17:19] == ("3", "1")
    cid = (await p.create_policy(old, policy(template="general"), None, user))["id"]
    svc = InsuranceService(db, cid)
    assert (await svc.my_status(emp))["previous"].id == r.id
    await svc._get_or_create_shell(emp)
    assert (await svc.list_registrations({1}, None, 1, 25)).total == 0
    assert len(list(load_workbook(BytesIO(await svc.export_xlsx({1}))).active.values)) == 1
    await p.employee_action(svc, emp, InsuranceAction(action="decline"))
    assert (await svc.my_status(emp))["period"]["declined"]
    new = await svc.save(emp, form(members=[member]))
    copied = new.members[0].document.id
    assert copied != original
    assert not await svc.delete_own_document(original, emp.id)
    general = list(load_workbook(BytesIO(await svc.export_xlsx({1}))).active.values)
    assert general[2][10:12] == ("پدر", "تحت تکفل")
    await svc.save(emp, form(account_number="2"))
    assert (await svc.get_document_for_download(copied, emp.id)).data == b"test"
    assert len((await svc.get_registration(emp.id)).members) == 0
    assert list(load_workbook(BytesIO(await old.export_xlsx({1}))).active.values) == prior
    ev = await db.scalar(select(Activity).where(Activity.contract_id == cid, Activity.kind == "edited"))
    assert ["حساب", "1", "2"] in ev.data["changes"]
    await svc.delete_registration(emp.id)
    assert (await svc.list_registrations({1}, None, 1, 25)).total == 0
    await api.coverage(new.id, InsuranceAction(action="restore"), db, user)
    assert (await svc.list_registrations({1}, None, 1, 25)).total == 1


@pytest.mark.asyncio
async def test_new_hire_once_and_change_review(env):
    db, emp, user = env
    emp.hire_date_jalali = dt(-90)
    cid = (
        await p.create_policy(
            InsuranceService(db), policy(start=dt(-30), opens=dt(-31), closes=dt(-20), wait=90), None, user
        )
    )["id"]
    svc = InsuranceService(db, cid)
    await p.process_windows(db)
    await p.process_windows(db)
    assert p.notify.await_count == 1
    assert await db.scalar(select(func.count(Grant.id))) == 1
    r = await svc.save(emp, form())
    grant = await db.scalar(select(Grant))
    await svc.delete_grant(grant.id, {1})
    await p.process_windows(db)
    assert not await svc.can_register(emp)
    action = InsuranceAction(action="request", reason="تولد فرزند", note="توضیح")
    await p.employee_action(svc, emp, action)
    with pytest.raises(HTTPException):
        await p.employee_action(svc, emp, action)
    event = await db.scalar(select(Activity).where(Activity.kind == "request"))
    with pytest.raises(HTTPException):
        await p.decide(db, event.id, InsuranceAction(action="approve"), {2}, user)
    await p.decide(db, event.id, InsuranceAction(action="approve"), {1}, user)
    assert await svc.can_register(emp)
    await p.process_windows(db)
    assert p.notify.await_count == 2
    with pytest.raises(HTTPException):
        await api.coverage(r.id, InsuranceAction(action="coverage", date=dt(-40)), db, user)
    await api.coverage(r.id, InsuranceAction(action="coverage", date=dt(0)), db, user)
    assert r.coverage_start == dt(0)


@pytest.mark.asyncio
async def test_public_reminder_dedup_and_eligibility(env):
    from datetime import datetime, timezone

    db, emp, user = env
    cid = (await p.create_policy(InsuranceService(db), policy(closes=dt(0), wait=90), None, user))["id"]
    await p.process_windows(db)
    await p.process_windows(db)
    assert p.notify.await_count == 1
    marker = await db.scalar(select(Activity).where(Activity.kind == "notice"))
    marker.created_at = datetime.now(timezone.utc) - timedelta(hours=25)
    await db.commit()
    await p.process_windows(db)
    await p.process_windows(db)
    assert p.notify.await_count == 2
    assert await db.scalar(select(func.count(Grant.id))) == 0
    assert await InsuranceService(db, cid).can_register(emp)


@pytest.mark.asyncio
async def test_short_public_window_preserves_new_hire_deadline(env):
    db, emp, user = env
    emp.hire_date_jalali = dt(-90)
    cid = (await p.create_policy(InsuranceService(db), policy(closes=dt(0), wait=90), None, user))["id"]
    await p.process_windows(db)
    await p.process_windows(db)
    grant = await db.scalar(select(Grant).where(Grant.contract_id == cid))
    assert grant is not None
    assert p.notify.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["approve", "reject"])
async def test_configured_decision_notice(env, action):
    from datetime import datetime
    from app.schemas.insurance import InsuranceSettingsIn, InsuranceSettingsOut
    from app.services.insurance_service import InsuranceError

    db, emp, user = env
    svc = InsuranceService(db, 1)
    reg = await svc.save(emp, form())
    event = await p.record(db, 1, emp.id, "request", "درخواست تغییرات", state="pending",
                           reason="ازدواج", registration_id=reg.id)
    msg = InsuranceSettingsIn(
        change_approved_title="تأیید {نوع درخواست}",
        change_approved_body="{نام پرسنل} · {قرارداد} · {مهلت ویرایش} · {پاسخ منابع انسانی}",
        change_rejected_title="رد {نوع درخواست}",
        change_rejected_body="{نام پرسنل} · {قرارداد} · {پاسخ منابع انسانی}",
    )
    await svc.update_settings(msg.model_dump(exclude_unset=True))
    await svc.update_settings({"reject_notice_body": "رد مدرک جداست"})
    db.expire_all()
    await db.refresh(emp)
    await db.refresh(user)
    await db.refresh(event)
    saved = InsuranceSettingsOut.model_validate(await svc.get_settings())
    assert saved.change_approved_title == msg.change_approved_title
    response = "توضیح {قرارداد}"
    await p.decide(db, event.id, InsuranceAction(action=action, note=response), {1}, user)
    prefix = "رضا نمونه · اولیه · "
    if action == "approve":
        title = "تأیید ازدواج"
        prefix += p.deadline_text(datetime.fromisoformat(event.data["until"])) + " · "
    else:
        title = "رد ازدواج"
    p.notify.assert_awaited_once_with(db, [emp.id], title, prefix + response, user.id)
    reset = await svc.update_settings({"change_approved_title":" "})
    assert reset["change_approved_title"] == p.CHANGE_DEFAULTS["change_approved_title"]
    assert reset["change_rejected_title"] == msg.change_rejected_title
    assert reset["reject_notice_body"] == "رد مدرک جداست"
    with pytest.raises(InsuranceError):
        await svc.update_settings({"change_rejected_body":"{مهلت ویرایش}"})
