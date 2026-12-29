"""I35. PG test requires a migrated, disposable local DB and an explicit flag."""

import asyncio, json, os, uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from app.core.payroll_loans import evidence, money, project
from app.services.payroll_common import ParsedReceiptItem


def slip(code, month="08", amount="۲۰٫۰۰۰٫۰۰۰", remaining="۱۰٫۰۰۰٫۰۰۰"):
    return ParsedReceiptItem(
        code,
        header_rows=[dict(label="سال", value="1405"), dict(label="ماه", value=month)],
        loan_table=([["other title", amount, remaining]], [amount]),
    )


def test_strict():
    assert project(slip("x"))["rows"] == [[20000000, 10000000]]
    assert project(slip("x", remaining="۰"))["rows"] == [[20000000, 0]]
    for s in ("20٫00", "۲,۰۰", "-1", "1.2", "", None, "20٫000٬000"):
        assert money(s) is None
        assert project(slip("x", remaining=s))["state"] == "number"
    assert project(slip("x", month=""))["state"] == "period"
    x = slip("x")
    x.loan_table[1][0] = "1"
    assert project(x)["state"] == "total"


def test_plan():
    from app.services.payroll_matching import plan
    from app.core.loan_rules import STATUS_ACTIVE

    def req(n):
        terms = [
            SimpleNamespace(seq=i, id=n * 10 + i, amount=a, due_month=f"1405/0{i+7}", paid_at=None)
            for i, a in enumerate((20000000, 10000000), 1)
        ]
        return SimpleNamespace(status=STATUS_ACTIVE, installments=terms)

    a, b = req(1), req(2)
    d = project(slip("x"))
    assert plan([a, b], d, set())[0] == "ambiguous"
    assert plan([a], d, {11})[0] == "manual"
    assert plan([a], d, set())[0] == "ready"
    assert plan([a], dict(d, rows=d["rows"] * 2), set())[0] == "ambiguous"
    assert plan([a], project(slip("x", remaining="0")), set())[0] == "balance"
    assert plan([a], dict(d, month="1405/07"), set())[0] == "due"


@pytest.mark.skipif(os.getenv("TEST_I35_DISPOSABLE") != "1", reason="Disposable PostgreSQL required")
def test_pg():
    asyncio.run(pg())


async def pg():
    from sqlalchemy import select
    from fastapi import HTTPException
    from app.models.loan import LoanRequest, LoanInstallment
    from app.models.site import Site
    from app.models.notice import NoticePriority
    from app.models.employee import Employee
    from app.models.user import User
    from app.models.payroll_receipt import PayrollReceipt, PayrollMatch
    from app.db.session import AsyncSessionLocal, engine
    from app.services.loan_service import LoanService
    from app.services.notice_service import NoticeService
    from app.services.payroll_service import PayrollNoticeService
    from app.api.v1.endpoints.payroll_reconciliation import review, report
    from app.api.v1.endpoints.notices import payroll_impact
    from app.core import loan_rules as R

    assert engine.url.host in ("localhost", "127.0.0.1")
    key = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        u = User(username=key, password_hash="disabled", is_superuser=True)
        s = Site(name=key, code=key)
        db.add_all([s, u])
        await db.flush()
        emp = Employee(site_id=s.id, personnel_code=key, first_name="test", last_name=key)
        db.add(emp)
        await db.flush()
        req = LoanRequest(
            site_id=s.id,
            employee_id=emp.id,
            type_title="test",
            amount_requested=30000000,
            status=R.STATUS_ACTIVE,
            installments=[
                LoanInstallment(seq=1, due_month="1405/08", amount=20000000),
                LoanInstallment(seq=2, due_month="1405/09", amount=10000000),
            ],
        )
        db.add(req)
        await db.commit()
        first = req.installments[0].id

        async def upload(item):
            async with AsyncSessionLocal() as other:
                return await PayrollNoticeService(other).create_payroll_notice(
                    u, "test", "test", NoticePriority.normal, b"", key, {s.id}
                )

        with patch("app.services.payroll_service.parse_payroll_file", return_value=[slip(key)]):
            both = await asyncio.gather(upload(None), upload(None))
        assert sorted(r.loan_installments_paid for r in both) == [0, 1]
        assert sum(r.loan_duplicates for r in both) == 1
        a, b = sorted(both, key=lambda r: -r.loan_installments_paid)
        with patch(
            "app.services.payroll_service.parse_payroll_file", return_value=[slip(key, "09", "10000000", "0")]
        ):
            c = await upload(None)
        assert c.loan_installments_paid == 1
        impact = await payroll_impact(a.notice.id, None, db, u)
        assert impact == dict(count=1, reopen=1, manual=0)

        async def check(state, flags):
            q = await LoanService(db)._load_request(req.id, lock=True)
            assert (
                q.status == state
                and [bool(i.paid_at) for i in sorted(q.installments, key=lambda x: x.seq)] == flags
            )
            await db.commit()

        await check(R.STATUS_SETTLED, [True, True])
        await NoticeService(db).delete_notice(a.notice.id, u)
        await check(R.STATUS_ACTIVE, [False, True])
        rec = await db.scalar(select(PayrollReceipt).where(PayrollReceipt.notice_id == b.notice.id))
        rid = rec.id

        async def run(token="", site=s.id):
            return await review(site, rid, token, None, db, u)

        with pytest.raises(HTTPException) as ex:
            await run(site=s.id + 1)
        assert ex.value.status_code == 404
        with patch("app.api.v1.endpoints.loans._access", AsyncMock(return_value={"loans.finance": set()})):
            with pytest.raises(HTTPException) as ex:
                await run()
            assert ex.value.status_code == 403
        p = await run()
        assert p["state"] == "ready" and p["token"]
        await check(R.STATUS_ACTIVE, [False, True])
        assert (await run(p["token"]))["state"] == "paid"
        with pytest.raises(HTTPException):
            await run(p["token"])
        await check(R.STATUS_SETTLED, [True, True])
        assert (await report(s.id, key, "1405/08", "", 1, False, db, u))["total"] == 0
        assert (await report(s.id, key, "1405/08", "", 1, False, db, u, history=True))["total"] == 1
        assert (await report(s.id, key, "", "", 1, True, db, u)).body[:2] == b"PK"
        service = LoanService(db)
        with patch.object(service, "serialize", AsyncMock(return_value={})):
            await service.finance_toggle_installment(first, u, {s.id})
            await service.finance_toggle_installment(first, u, {s.id})
        await NoticeService(db).delete_notice(b.notice.id, u)
        await check(R.STATUS_SETTLED, [True, True])
        await NoticeService(db).delete_notice(c.notice.id, u)
        await check(R.STATUS_ACTIVE, [True, False])
        with patch("app.services.payroll_service.parse_payroll_file", return_value=[slip(key)]):
            d = await upload(None)
        assert d.loan_installments_paid == 0 and d.loan_review == 1
        await check(R.STATUS_ACTIVE, [True, False])
        # Legacy Excel only retained the outer columns. Require an exact matching
        # display projection and explicit preview before accepting the source file.
        from io import BytesIO
        from fastapi import UploadFile
        from openpyxl import Workbook
        from app.services.payroll_xlsx import parse_salary_receipt_items_xlsx

        book = Workbook()
        for row in [
            [1405, "سال", 9, "فیش حقوق ماه"],
            [key, "کد پرسنلی:"],
            ["وام", None, None, "کسور"],
            ["مانده", "مبلغ قسط", "نام وام"],
            [0, 10000000, "جدید"],
            [None, "جمع اقساط وام"],
            [10000000],
        ]:
            book.active.append(row)
        content = BytesIO()
        book.save(content)
        original = content.getvalue()
        old = parse_salary_receipt_items_xlsx(original)[0]
        old.loan_table = None
        with patch("app.services.payroll_service.parse_payroll_file", return_value=[old]):
            history = await upload(None)
        legacy = await db.scalar(select(PayrollReceipt).where(PayrollReceipt.notice_id == history.notice.id))
        legacy.loan_site = legacy.loan_result = legacy.loan_month = legacy.loan_data = None
        await db.commit()
        rid = legacy.id
        assert (await run())["state"] == "format"

        async def original_review(token=""):
            return await review(s.id, rid, token, UploadFile(filename="old.xlsx", file=BytesIO(original)), db, u)

        previous = await original_review()
        assert previous["state"] == "ready"
        await check(R.STATUS_ACTIVE, [True, False])
        assert (await original_review(previous["token"]))["state"] == "paid"
        await check(R.STATUS_SETTLED, [True, True])
        await NoticeService(db).delete_notice(history.notice.id, u)
        await check(R.STATUS_ACTIVE, [True, False])
    await engine.dispose()


def test_xlsx_and_xml_same_evidence_no_change_to_display():
    from io import BytesIO
    from openpyxl import Workbook
    from app.services.payroll_xlsx import parse_salary_receipt_items_xlsx
    from app.services.payroll_xml import parse_salary_receipt_items

    raw = """<Root><SalaryReceiptItem Code="351" Textbox3="کد پرسنلی:" Year="1405" Textbox1="سال" Month="08" Textbox2="ماه"><SalaryReceiptLoan>
    <Row0><Column0 x="مانده"/><Column1 x="مبلغ قسط"/><Column2 x="نام وام"/></Row0>
    <Details1><Column0 x="۰"/><Column1 x="۲۰٫۰۰۰٫۰۰۰"/><Column2 x="الف"/></Details1>
    <Details2><Column0 x="۱۰۰٫۰۰۰"/><Column1 x="۵۰٫۰۰۰"/><Column2 x="ب"/></Details2>
    </SalaryReceiptLoan><Total Textbox21="۲۰٫۰۵۰٫۰۰۰" Textbox22="جمع اقساط وام"/></SalaryReceiptItem></Root>"""
    xml = parse_salary_receipt_items(raw.encode())[0]
    wb = Workbook()
    for row in [
        [1405, "سال", 8, "فیش حقوق ماه"],
        ["351", "کد پرسنلی:"],
        ["وام", None, None, "کسور"],
        ["مانده", "مبلغ قسط", "نام وام"],
        [0, "۲۰٫۰۰۰٫۰۰۰", "ج"],
        [100000, 50000, "د"],
        [None, "جمع اقساط وام"],
        [20050000],
    ]:
        wb.active.append(row)
    buf = BytesIO()
    wb.save(buf)
    excel = parse_salary_receipt_items_xlsx(buf.getvalue())[0]
    for item in (excel, xml):
        original = item.fields
        assert project(item) == dict(
            state="ready", month="1405/08", total=20050000, rows=[[20000000, 0], [50000, 100000]]
        )
        assert original == item.fields
