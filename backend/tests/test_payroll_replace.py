"""Scoped multi-loan decisions and reversible replacement. Only local disposable PG."""

import asyncio, json, os, uuid
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace as N
import pytest


def test_independent_rows():
    from app.services.payroll_matching import resolve, R

    def loan(i, a, b):
        return N(
            status=R.STATUS_ACTIVE,
            installments=[
                N(id=i, seq=1, due_month="1405/08", amount=a, paid_at=None),
                N(id=100 + i, seq=2, due_month="1405/09", amount=b, paid_at=None),
            ],
        )

    def go(rows, loans, choices=None):
        return resolve(loans, N(id=9), dict(state="ready", month="1405/08", rows=rows), [], set(), choices=choices)

    a, b = loan(1, 20, 80), loan(2, 10, 40)
    states, _, pairs = go([[10, 40], [20, 80]], [a])
    assert states == {1: "ready"} and pairs[0][2] == 2
    assert go([[20, 80], [11, 40]], [a, b])[0] == {1: "ready", 2: "amount"}
    assert go([[20, 80], [10, 41]], [a, b])[0] == {1: "ready", 2: "balance"}
    b.installments[0].manual_override = True
    assert go([[20, 80], [10, 40]], [a, b])[0] == {1: "ready", 2: "manual_cancel"}
    b = loan(2, 20, 80)
    assert go([[20, 80]], [a, b])[0] == {1: "ambiguous", 2: "ambiguous"}
    assert go([[20, 80]], [a, b], {"2": 1})[0] == {1: "ambiguous", 2: "ready"}
    with pytest.raises(ValueError):
        go([[20, 80]], [a, b], {"1": 1, "2": 1})
    with pytest.raises(ValueError):
        go([[20, 80], [10, 10]], [a, b], {"1": 2})
    assert len(go([[20, 80], [20, 80]], [a, b], {"1": 2, "2": 1})[2]) == 2


@pytest.mark.skipif(os.getenv("TEST_I35_DISPOSABLE") != "1", reason="Disposable PostgreSQL required")
def test_restore():
    asyncio.run(scenarios())


async def scenarios():
    from fastapi import HTTPException
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal, engine
    from app.models.employee import Employee
    from app.models.site import Site
    from app.models.user import User
    from app.models.notice import Notice, NoticePriority, NoticeStatus, NoticeType
    from app.models.loan import LoanRequest as Loan, LoanInstallment as Term
    from app.models.payroll_receipt import PayrollReceipt, PayrollMatch
    from app.services.notice_service import NoticeService
    from app.services.payroll_matching import process
    from app.api.v1.endpoints.payroll_reconciliation import preview_batch, confirm_batch, Confirmation
    from app.api.v1.endpoints.notices import payroll_impact
    from app.core import loan_rules as R

    assert engine.url.host in ("127.0.0.1", "localhost")
    key = uuid.uuid4().hex[:8]
    stamp = datetime.now(timezone.utc) - timedelta(days=10)
    async with AsyncSessionLocal() as db:
        user = User(username=key, password_hash="disabled", is_superuser=True)
        s = Site(name=key, code=key)
        db.add_all([s, user])
        await db.flush()
        e = Employee(site_id=s.id, personnel_code=key, first_name="test", last_name=key)
        db.add(e)
        await db.flush()
        sid = s.id
        ts = []
        for i in [1, 2, 3]:
            t = Term(
                seq=1,
                amount=i * 100,
                due_month="1405/08",
                paid_at=stamp if i == 1 else None,
                manual_override=i != 3,
            )
            db.add(
                Loan(
                    site_id=sid,
                    employee_id=e.id,
                    type_title="test",
                    amount_requested=t.amount,
                    status=R.STATUS_SETTLED if i == 1 else R.STATUS_ACTIVE,
                    settled_at=stamp if i == 1 else None,
                    installments=[t],
                )
            )
            ts.append(t)
        await db.flush()

        async def new():
            n = Notice(
                sender_id=user.id,
                title="test",
                body="test",
                priority=NoticePriority.normal,
                status=NoticeStatus.published,
                notice_type=NoticeType.payroll,
            )
            db.add(n)
            await db.flush()
            data = dict(state="ready", month="1405/08", rows=[[50, 0], [300, 0], [100, 0], [200, 0]], total=650)
            db.add(
                PayrollReceipt(
                    notice_id=n.id,
                    employee_id=e.id,
                    source_personnel_code=key,
                    fields_json="[]",
                    loan_site=sid,
                    loan_data=json.dumps(data),
                    loan_month="1405/08",
                    loan_result="pending",
                    created_at=stamp,
                )
            )
            await db.commit()
            return n.id

        async def preview(n, replace=False):
            return await preview_batch(sid, "", "", str(n), "", None, db, user, replace, True, "{}")

        async def post(p):
            return await confirm_batch(sid, Confirmation(**p, approve_replacements=True), db, user)

        async def check():
            for t in ts:
                await db.refresh(t)
            assert ts[0].paid_at == stamp and ts[0].manual_override and not ts[0].paid_source
            assert not ts[1].paid_at and ts[1].manual_override
            assert not ts[2].paid_at
            assert (await db.get(Loan, ts[0].request_id, populate_existing=True)).settled_at == stamp

        a = await new()
        assert (await preview(a))["counts"] == {"manual_cancel": 1, "ready": 1}
        p = await preview(a, True)
        assert p["counts"] == dict(replace=2, ready=1)
        with pytest.raises(HTTPException):
            await confirm_batch(sid, Confirmation(**p), db, user)
        await check()
        assert (await post(p))["paid"] == 3
        assert (await payroll_impact(a, None, db, user)) == dict(count=2, reopen=2, manual=1)
        await NoticeService(db).delete_notice(a, user)
        await check()
        b = await new()
        assert (await process(db, b))[0] == 1
        await db.refresh(ts[2])
        source, time = ts[2].paid_source, ts[2].paid_at
        m = await db.scalar(
            select(PayrollMatch).where(PayrollMatch.installment_id == ts[2].id, PayrollMatch.reversed_at.is_(None))
        )
        assert m.row_no == 2
        c = await new()
        assert (await post(await preview(c, True)))["paid"] == 3
        await NoticeService(db).delete_notice(c, user)
        await db.refresh(ts[2])
        assert (ts[2].paid_source, ts[2].paid_at) == (source, time)
        d = await new()
        assert (await post(await preview(d, True)))["paid"] == 3
        await NoticeService(db).delete_notice(b, user)
        await NoticeService(db).delete_notice(d, user)
        await check()
    await engine.dispose()
