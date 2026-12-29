"""No external calls. Only use a local, disposable PG at 192_i35."""

import asyncio
from datetime import datetime, timezone
import json, os, uuid
from unittest.mock import patch
import pytest


@pytest.mark.skipif(os.getenv("TEST_I35_DISPOSABLE") != "1", reason="Disposable PostgreSQL required")
def test_batch():
    asyncio.run(scenarios())


async def scenarios():
    from sqlalchemy import select
    from fastapi import HTTPException
    from app.models.loan import LoanRequest as Loan, LoanInstallment as Term
    from app.models.employee import Employee
    from app.models.site import Site
    from app.models.user import User
    from app.models.notice import Notice, NoticePriority, NoticeStatus, NoticeType
    from app.models.payroll_receipt import PayrollReceipt, PayrollMatch
    from app.db.session import AsyncSessionLocal, engine
    from app.services.notice_service import NoticeService
    from app.api.v1.endpoints.payroll_reconciliation import preview_batch, confirm_batch, Confirmation, report
    from app.core import loan_rules as R

    assert engine.url.host in ("127.0.0.1", "localhost")
    key = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        user = User(username=key, password_hash="disabled", is_superuser=True)
        site = Site(name=key, code=key)
        db.add_all([site, user])
        await db.flush()
        uid, sid = user.id, site.id
        people = []
        for i in range(7):
            employee = Employee(site_id=sid, personnel_code=key + str(i), first_name="test", last_name=str(i))
            db.add(employee)
            await db.flush()
            people.append((employee.id, employee.personnel_code))
            if i == 0:
                continue
            terms = [Term(seq=1, amount=100, due_month="1490/08" if i == 1 else "1405/08")]
            if i == 2:
                terms.append(Term(seq=2, amount=100, due_month="1405/09"))
            db.add(
                Loan(
                    site_id=sid,
                    employee_id=employee.id,
                    type_title="test",
                    amount_requested=100 * len(terms),
                    status=R.STATUS_WAITING_FINANCE if i == 3 else R.STATUS_ACTIVE,
                    installments=terms,
                )
            )

        async def create(month, persons):
            notice = Notice(
                sender_id=uid,
                title=month,
                body="test",
                priority=NoticePriority.normal,
                status=NoticeStatus.published,
                notice_type=NoticeType.payroll,
            )
            db.add(notice)
            await db.flush()
            for i in persons:
                eid, code = people[i]
                fields = [dict(label="سال", value="1405", section=""), dict(label="ماه", value=month, section="")]
                if i != 5:
                    amount = 99 if i == 6 else 100
                    fields += [
                        dict(label=k, value=str(v), section="وام")
                        for k, v in [
                            ("نام وام", "other title"),
                            ("مبلغ قسط", amount),
                            ("مانده", 100 if i == 2 and month == "08" else 0),
                        ]
                    ]
                    fields.append(dict(label="جمع اقساط وام", value=str(amount), section="__footer__"))
                db.add(
                    PayrollReceipt(
                        notice_id=notice.id,
                        employee_id=eid,
                        source_personnel_code=code,
                        fields_json=json.dumps(fields),
                        created_at=datetime.now(timezone.utc),
                    )
                )
            await db.commit()
            return notice.id

        a = await create("08", [0, 1, 2, 3, 5, 6])
        b = await create("09", [2])

        async def preview(ids):
            return await preview_batch(sid, "", "", ids, "", None, db, user)

        ids = f"{b},{a}"
        p = await preview(ids)
        assert [x["month"] for x in p["items"]] == ["1405/08"] * 4 + ["1405/09"]
        assert p["counts"] == dict(ready=2, empty_due=1, amount=1, absent=1)
        assert len(p["actions"]) == 2 and p["proof"]
        confirm = Confirmation(**p)
        with pytest.raises(HTTPException):
            await confirm_batch(sid + 1, confirm, db, user)
        bad = confirm.model_copy(deep=True)
        bad.actions[0]["data"]["rows"][0][0] = 200
        with pytest.raises(HTTPException):
            await confirm_batch(sid, bad, db, user)
        duplicate = await create("08", [2])
        assert (await preview(f"{a},{duplicate}"))["counts"]["multiple"] == 1
        await NoticeService(db).delete_notice(duplicate, user)
        # Another session changes the later installment after preview. Neither month may post.
        term_id = confirm.actions[1]["pairs"][0][1]
        async with AsyncSessionLocal() as other:
            term = await other.get(Term, term_id)
            term.manual_override = True
            await other.commit()
        with pytest.raises(HTTPException) as ex:
            await confirm_batch(sid, confirm, db, user)
        assert ex.value.status_code == 409
        await db.refresh(user)
        assert not await db.scalar(
            select(PayrollMatch.id).where(PayrollMatch.receipt_id == confirm.actions[0]["receipt"])
        )
        (await db.get(Term, term_id)).manual_override = False
        await db.commit()
        confirm = Confirmation(**(await preview(ids)))
        await db.commit()

        async def submit():
            async with AsyncSessionLocal() as conn:
                try:
                    return (await confirm_batch(sid, confirm, conn, await conn.get(User, uid)))["paid"]
                except HTTPException as e:
                    return e.status_code

        assert sorted(await asyncio.gather(submit(), submit())) == [2, 409]
        db.expire_all()
        await db.refresh(user)
        assert (await report(sid, "", "", "", 1, False, db, user))["total"] == 3
        assert (await report(sid, "", "", "", 1, False, db, user, history=True))["total"] == 2
        await NoticeService(db).delete_notice(a, user)
        assert (await report(sid, "", "", "", 1, False, db, user, history=True))["total"] == 1
        assert (await report(sid, "", "۱۴۰۵/۰۸", "", 1, False, db, user))["total"] == 4
    await engine.dispose()
