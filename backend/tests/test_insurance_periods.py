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


async def seed_legacy(db, emp):
    shell = await InsuranceService(db, 1)._get_or_create_shell(emp)
    shell.insurance_no = "1234567890"
    await db.commit()


@pytest.mark.asyncio
async def test_empty_legacy_is_hidden_until_first_contract(env):
    db, emp, user = env
    svc = InsuranceService(db)
    assert await p.contracts(db) == []
    status = await svc.my_status(emp)
    assert status["period"] is None and not status["enabled"]
    with pytest.raises(HTTPException):
        await api.policy_scope(db, 1, None)
    with pytest.raises(InsuranceDisabledError):
        await svc.save(emp, form())
    cid = (await p.create_policy(svc, policy(), None, user))["id"]
    assert cid != 1 and [c.id for c in await p.contracts(db)] == [cid]
    assert await InsuranceService(db, cid).can_register(emp)


@pytest.mark.asyncio
async def test_fresh_install_without_any_policy(env):
    db, emp, _ = env
    await db.delete(await db.get(Contract, 1))
    await db.commit()
    svc = InsuranceService(db)
    assert not await svc.can_register(emp)
    assert (await svc.my_status(emp))["period"] is None


@pytest.mark.asyncio
async def test_legacy_grant_does_not_create_public_enrollment(env):
    from datetime import datetime, timezone

    db, emp, user = env
    now = datetime.now(timezone.utc)
    grant = Grant(contract_id=1, employee_id=emp.id, created_by_user_id=user.id,
                  starts_at=now - timedelta(days=1), ends_at=now + timedelta(days=1))
    db.add(grant)
    await db.commit()
    svc = InsuranceService(db, 1)
    assert await svc.can_register(emp)
    await svc.save(emp, form())
    grant.revoked_at = now
    await db.commit()
    assert not await svc.can_register(emp)
    assert (await svc.my_status(emp))["registration"]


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
async def test_renewal_preserves_documents_and_iran_codes(env, tmp_path, monkeypatch):
    from app.services import file_store
    from app.services.insurance_service import InsuranceError
    monkeypatch.setattr(file_store,"root",lambda: tmp_path)
    db, emp, user = env
    await seed_legacy(db, emp)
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
    await api.update_legacy_contract(legacy_input(), db, user)
    assert await old.can_register(emp)
    assert (await old.get_registration(emp.id)).members[0].document.id == original
    assert list(load_workbook(BytesIO(await old.export_xlsx({1}))).active.values) == prior
    cid = (await p.create_policy(old, policy(template="general"), None, user))["id"]
    svc = InsuranceService(db, cid)
    assert (await svc.my_status(emp))["previous"].id == r.id
    await svc._get_or_create_shell(emp)
    assert (await svc.list_registrations({1}, None, 1, 25)).total == 0
    assert len(list(load_workbook(BytesIO(await svc.export_xlsx({1}))).active.values)) == 1
    await p.employee_action(svc, emp, InsuranceAction(action="decline"))
    assert (await svc.my_status(emp))["period"]["declined"]
    assert (await svc.my_status(emp))["previous"].members[0].document is None
    with pytest.raises(InsuranceError, match="مدرک جدید"):
        await svc.save(emp, form(members=[member]))
    content = b"%PDF-1.4 new policy document %%EOF"
    evidence = await svc.upload_document(emp,"new.pdf","application/pdf",content)
    member.update(document_id=evidence.id)
    new = await svc.save(emp, form(members=[member]))
    copied = new.members[0].document.id
    assert copied == evidence.id
    assert copied != original
    assert not await svc.delete_own_document(original, emp.id)
    general = list(load_workbook(BytesIO(await svc.export_xlsx({1}))).active.values)
    assert general[2][10:12] == ("پدر", "تحت تکفل")
    await svc.save(emp, form(account_number="2"))
    doc = await svc.get_document_for_download(copied, emp.id)
    assert doc.data is None and await file_store.required(doc, "insurance") == content
    assert (await old.get_document_for_download(original, emp.id)).data == b"test"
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
    await seed_legacy(db, emp)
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


def legacy_input(**overrides):
    fields = dict(title="قرارداد قبلی", number="۱۰۱", unit="days", wait=90, days=7, hire_enabled=True)
    return api.LegacyContractIn(**{**fields, **overrides})


@pytest.mark.asyncio
async def test_legacy_hires_once_preserve_deadline(env):
    db, emp, user = env
    await seed_legacy(db, emp)
    hire = Employee(id=2, site_id=1, first_name="تست", last_name="تست", personnel_code="011",
                    hire_date_jalali=dt(-89))
    db.add(hire)
    await db.commit()
    svc = InsuranceService(db, 1)
    await api.update_legacy_contract(legacy_input(), db, user)
    assert not await svc.can_register(hire)
    await p.process_windows(db)
    assert not p.notify.called
    hire.hire_date_jalali = dt(-90)
    await db.commit()
    await p.process_windows(db)
    grant = await db.scalar(select(Grant))
    assert grant.employee_id == hire.id
    assert grant.ends_at.replace(tzinfo=p.timezone.utc) == p.midnight_after(p.today()+timedelta(days=6))
    assert await svc.can_register(hire)
    old_end = grant.ends_at
    await api.update_legacy_contract(legacy_input(days=2, wait=89), db, user)
    await p.process_windows(db)
    await db.refresh(grant)
    assert grant.ends_at == old_end and p.notify.await_count == 1
    grant.revoked_at = p.datetime.now(p.timezone.utc)
    await db.commit()
    await p.process_windows(db)
    assert not await svc.can_register(hire)
    assert await db.scalar(select(func.count(Grant.id))) == 1
    assert (await db.get(Contract, 1)).config["template"] == "iran"


@pytest.mark.asyncio
async def test_legacy_guards(env, monkeypatch):
    db, emp, user = env
    with pytest.raises(HTTPException) as ex:
        await api.update_legacy_contract(legacy_input(), db, user)
    assert ex.value.status_code == 404
    await seed_legacy(db, emp)
    with pytest.raises(HTTPException) as ex:
        await api.update_legacy_contract(legacy_input(unit="months", wait=241), db, user)
    assert ex.value.status_code == 422
    with pytest.raises(ValueError):
        legacy_input(template="general")
    with pytest.raises(ValueError):
        legacy_input(days=0)
    await p.create_policy(InsuranceService(db), policy(sites=[1, 2]), None, user)
    with pytest.raises(HTTPException) as ex:
        await api.update_legacy_contract(legacy_input(), db, user)
    assert ex.value.status_code == 409
    monkeypatch.setattr(api, "get_sites_with_permission", AsyncMock(return_value={1}))
    with pytest.raises(HTTPException) as ex:
        await api.update_legacy_contract(legacy_input(), db, user)
    assert ex.value.status_code == 403


@pytest.mark.asyncio
async def test_full_edit_import_and_active_contract(env):
    db, emp, user = env
    await seed_legacy(db, emp)
    svc = InsuranceService(db, 1)
    original = await svc.save(emp, form())
    xlsx = list(load_workbook(BytesIO(await svc.export_xlsx({1}))).active.values)
    assert (await api.list_contracts(db, user))[0]["undated"]
    assert await api.create_contract(policy(start=dt(-30), opens=dt(-40)), 1, db, user) == {"id": 1}
    assert list(load_workbook(BytesIO(await svc.export_xlsx({1}))).active.values) == xlsx
    assert (await svc.my_status(emp))["registration"].id == original.id
    assert await svc.can_register(emp)
    with pytest.raises(HTTPException):
        await api.update_legacy_contract(legacy_input(), db, user)
    with pytest.raises(HTTPException):
        await p.create_policy(svc, policy(), None, user)
    changed = policy(title="ویرایش", number="122", insurer="بیمه نمونه", template="general",
                     sites=[1, 2], notes=["متن جدید"], start=dt(-31), end=dt(200),
                     opens=dt(-39), closes=dt(-2), wait=2, unit="months", days=11,
                     hire_enabled=False, rate_table={**DEFAULT_RATE_TABLE, "unit": "ریال"})
    await api.create_contract(changed, 1, db, user)
    current, = await api.list_contracts(db, user)
    assert not current["undated"] and current["editable"]
    assert current["title"] == changed.title and current["sites"] == [1, 2]
    assert current["number"] == "122" and current["template"] == "general"
    status = await svc.my_status(emp)
    assert not status["enabled"] and status["notes"] == ["متن جدید"]
    assert status["rate_table"]["unit"] == "ریال"
    assert len(list(load_workbook(BytesIO(await svc.export_xlsx({1}))).active.values)[0]) != 31
    with pytest.raises(HTTPException) as denied:
        await p.create_policy(svc, policy(), {1}, user, 1)
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException) as protected:
        await p.create_policy(svc, policy(sites=[2]), None, user, 1)
    assert protected.value.status_code == 409
    await api.create_contract(policy(), 1, db, user)
    assert list(load_workbook(BytesIO(await svc.export_xlsx({1}))).active.values) == xlsx


@pytest.mark.asyncio
async def test_edit_started_policy_and_archived_dates(env):
    db, emp, user = env
    svc = InsuranceService(db)
    cid = (await p.create_policy(svc, policy(start=dt(-1)), None, user))["id"]
    assert (await api.list_contracts(db, user))[0]["editable"]
    await p.create_policy(svc, policy(sites=[2], start=dt(-30), end=dt(-8),
                                      opens=dt(-32), closes=dt(-20)), {1, 2}, user, cid)
    assert (await api.list_contracts(db, user))[0]["archived"]
    assert await api.policy_scope(db, cid, None) == {2}
    await p.create_policy(svc, policy(sites=[1, 2]), None, user, cid)
    await p.process_windows(db)
    await p.create_policy(svc, policy(title="اصلاح"), None, user, cid)
    await p.process_windows(db)
    assert p.notify.await_count == 1
    assert await InsuranceService(db, cid).can_register(emp)


@pytest.mark.asyncio
async def test_removal_requires_explicit_current_document_not_reused(env):
    from app.services.insurance_service import InsuranceError
    db, emp, _ = env
    await seed_legacy(db, emp)
    svc = InsuranceService(db, 1)
    member = dict(member_type="father", first_name="نمونه", father_name="رضا", last_name="الف",
                  birth_certificate_no="6", birth_date="1330/01/01", national_id="0013542419",
                  marital_status=3, kafala_status="no")
    reg = await svc.save(emp, form(members=[member]))
    doc = Document(member_id=reg.members[0].id, file_name="x.pdf", data=b"test",
                   size_bytes=4, content_type="application/pdf")
    db.add(doc)
    await db.commit()
    doc_id = doc.id
    with pytest.raises(InsuranceError):
        await svc.save(emp, form(remove_document_ids=[doc_id + 10]))
    with pytest.raises(InsuranceError):
        await svc.save(emp, form(members=[dict(member, kafala_status="yes", document_id=doc_id)],
                                 remove_document_ids=[doc_id]))
    assert await svc.get_document_for_download(doc_id, emp.id)
    await svc.save(emp, form(remove_document_ids=[doc_id]))
    assert await svc.get_document_for_download(doc_id, emp.id) is None


@pytest.mark.asyncio
async def test_latest_changes_and_workbook_boundaries(env):
    db, emp, user = env
    await seed_legacy(db, emp)
    svc = InsuranceService(db, 1)
    reg = await svc.save(emp, form())
    contract = await db.get(Contract, 1)

    async def verify(expected, sites={1}, search=None):
        data = await svc.list_registrations(sites, search, 1, 1, "latest_changes")
        assert data.total == expected
        book = load_workbook(BytesIO(await svc.export_xlsx(sites, "latest_changes", search)))
        rows = list(book.active.values)
        assert len(rows) == expected + 1
        assert len(rows[0]) == 31
        if expected:
            assert rows[1][:7] == ("3", "144", "23", "1", "5", "12", "9999999")

    await verify(0)  # legacy without a deadline
    contract.config = policy(opens=dt(-20), closes=dt(-2), start=dt(-10)).model_dump()
    cutoff = p.midnight_after(p.parse(dt(-2))).astimezone(p.timezone.utc)
    reg.submitted_at = cutoff - timedelta(microseconds=1)
    reg.edited_at = None
    reg.updated_at = cutoff + timedelta(days=1)
    await db.commit()
    await verify(0)
    reg.edited_at = cutoff
    await db.commit()
    await verify(1)
    await verify(0, {2})
    await verify(0, search="ناشناخته")
    await verify(1, search="۰۱۰")
    reg.edited_at = None
    reg.submitted_at = cutoff
    await db.commit()
    await verify(1)
    reg.withdrawn_at = cutoff
    await db.commit()
    await verify(0)


@pytest.mark.asyncio
async def test_status_export_and_departure_source(env, monkeypatch):
    from app.sync_engine.sync_service import SyncService
    from app.sync_engine.adapters.mssql_adapter import MSSQLAdapter
    from unittest.mock import MagicMock
    from types import SimpleNamespace
    db, emp, user = env
    await seed_legacy(db, emp)
    svc = InsuranceService(db, 1)
    member = dict(member_type="father", first_name="نمونه", father_name="رضا", last_name="الف",
                  birth_certificate_no="6", birth_date="1330/01/01", national_id="0013542419",
                  marital_status=3, kafala_status="no")
    reg = await svc.save(emp, form(members=[member]))
    m = reg.members[0]
    db.add(Document(member_id=m.id, file_name="a.pdf", data=b"test", size_bytes=4, content_type="application/pdf"))
    m.document_rejected_at = p.midnight_after(p.today())
    reg.employee_left_at = p.midnight_after(p.today())
    emp.is_active = False
    await db.commit()

    mapping = SimpleNamespace(termination_date_column="CutDate", personnel_code_column="Emp_No",
        table_name="dbo.Employee", is_active_column="IsCut", is_active_inverted=True,
        branch_code_column="Branch", branch_code_value="1", department_column="Section")
    adapter = object.__new__(MSSQLAdapter)
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [("010", 14040602, 1, 1, 1), ("010", 14041010, 1, 2, 1),
                                    ("010", 14041111, 1, 1, 27), ("010", 14041212, 0, 1, 1)]
    monkeypatch.setattr(adapter, "_connect", lambda: conn)
    monkeypatch.setattr(SyncService, "_get_mapping", AsyncMock(return_value=mapping))
    monkeypatch.setattr(SyncService, "_get_site_connection", AsyncMock(return_value=object()))
    monkeypatch.setattr(SyncService, "_build_adapter", lambda *args: adapter)
    monkeypatch.setattr(SyncService, "_resolve_org_scope", AsyncMock(return_value=({"1":1,"27":2}, {2})))
    for status in (None, "left", "left_unreviewed", "rejected", "with_documents", "non_dependent"):
        data = await svc.list_registrations({1}, None, 1, 1, status)
        assert data.total == 1
        assert data.items[0].termination_date == "1404/06/02"
        assert cursor.execute.call_args.args[1] == ("010",)
        xlsx = list(load_workbook(BytesIO(await svc.export_xlsx({1}, status))).active.values)
        assert len(xlsx) == 3 and len(xlsx[0]) == 31
    reg.left_reviewed_at = reg.employee_left_at
    await db.commit()
    assert len(list(load_workbook(BytesIO(await svc.export_xlsx({1}, "left_unreviewed"))).active.values)) == 1
    cursor.fetchall.side_effect = ConnectionError()
    assert (await svc.list_registrations({1}, None, 1, 1, "left")).items[0].termination_date is None
