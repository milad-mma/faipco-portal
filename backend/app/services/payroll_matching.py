"""One authoritative deduction per employee/period row. Caller owns commit."""

import json
from datetime import datetime, timezone
from sqlalchemy import select, update
from app.core import loan_rules as R
from app.core.payroll_loans import evidence
from app.models.employee import Employee
from app.models.loan import LoanRequest
from app.models.notice import Notice
from app.models.payroll_receipt import PayrollMatch as Match, PayrollReceipt as Receipt
from app.services.loan_service import LoanService


def now():
    return datetime.now(timezone.utc)


def snapshot(rec):
    if rec.loan_data:
        return json.loads(rec.loan_data)
    try:
        return evidence(json.loads(rec.fields_json))
    except Exception:
        return dict(month=None, rows=[], state="format")


def plan(requests, data, blocked):
    """Match only the actual due period. Later payments cannot shift historical balances."""
    month = data["month"]
    chosen = []
    if not requests:
        return "missing", []
    for amount, balance in data["rows"]:
        options = []
        reason = "amount"
        for req in requests:
            schedule = sorted(req.installments, key=lambda x: x.seq)
            due = [i for i in schedule if i.due_month == month]
            if len(due) != 1:
                if reason == "amount":
                    reason = "due"
                continue
            inst = due[0]
            if inst.amount != amount:
                continue
            if sum(i.amount for i in schedule if i.seq > inst.seq) != balance:
                reason = "balance"
                continue
            if (
                inst.paid_at
                or getattr(inst, "manual_override", False)
                or inst.id in blocked
                or req.status != R.STATUS_ACTIVE
            ):
                return "manual", []
            options.append((req, inst))
        if not options:
            return reason, []
        if len(options) != 1 or options[0] in chosen:
            return "ambiguous", []
        chosen.append(options[0])
    return "ready", chosen


async def evaluate(service, rec, data, actor, apply=False):
    db = service.db
    month = data.get("month")
    if data["state"] != "ready":
        return data["state"], []
    emp = await db.get(Employee, rec.employee_id, with_for_update=True, populate_existing=True)
    if (
        not emp
        or rec.source_personnel_code != emp.personnel_code
        or (rec.loan_site is not None and rec.loan_site != emp.site_id)
    ):
        return "scope", []
    if rec.loan_site is None and await db.scalar(
        select(Employee.id).where(Employee.personnel_code == emp.personnel_code, Employee.id != emp.id).limit(1)
    ):
        return "scope", []
    ids = (
        await db.scalars(
            select(LoanRequest.id)
            .where(
                LoanRequest.employee_id == emp.id,
                LoanRequest.site_id == emp.site_id,
                LoanRequest.status.in_([R.STATUS_ACTIVE, R.STATUS_SETTLED]),
            )
            .order_by(LoanRequest.id)
        )
    ).all()
    requests = [await service._load_request(i, lock=True) for i in ids]
    active = (
        await db.scalars(
            select(Match)
            .join(Receipt, Receipt.id == Match.receipt_id)
            .where(Receipt.employee_id == emp.id, Match.month == month, Match.reversed_at.is_(None))
        )
    ).all()
    blocked = set(
        (
            await db.scalars(select(Match.installment_id).where(Match.request_id.in_(ids), Match.manual.is_(True)))
        ).all()
    )
    state, pairs = assess(requests, rec, data, active, blocked)
    details = [[q.id, i.id, i.seq] for q, i in pairs]
    if not apply or not pairs:
        return state, details
    record(service, rec, data, pairs, actor)
    await db.flush()
    return "paid", details


def assess(requests, rec, data, active, blocked):
    month = data.get("month")
    if data["state"] != "ready":
        return data["state"], []
    if active:
        if any(m.manual for m in active):
            return "manual", []
        if any(m.request_id not in {req.id for req in requests} for m in active):
            return "scope", []
        same = sorted((m.amount, m.balance) for m in active) == sorted(map(tuple, data["rows"]))
        return ("paid" if all(m.receipt_id == rec.id for m in active) else "duplicate" if same else "conflict"), []
    if any(
        e.action == "installment_unpaid" and e.actor_user_id and f"({month})" in (e.note or "")
        for q in requests
        for e in q.events
    ):
        return "manual", []
    if any(
        (i.paid_source or "").startswith("payslip-notice:") or i.paid_source == f"payslip:{month}"
        for req in requests
        for i in req.installments
    ):
        return "legacy", []
    return plan(requests, data, blocked)


def record(service, rec, data, pairs, actor):
    db = service.db
    month = data["month"]
    for n, (req, inst) in enumerate(pairs, 1):
        amount, balance = data["rows"][n - 1]
        stamp = now()
        db.add(
            Match(
                receipt_id=rec.id,
                request_id=req.id,
                installment_id=inst.id,
                month=month,
                row_no=n,
                amount=amount,
                balance=balance,
                created_at=stamp,
                actor_id=actor,
            )
        )
        inst.paid_at = stamp
        inst.paid_source = f"receipt:{rec.id}"
        service._event(
            req,
            "installment_paid",
            "فیش حقوقی",
            actor,
            f"قسط {inst.seq}، دوره {month}، اطلاعیه {rec.notice_id}، فیش {rec.id}",
        )
        service._sync_settled(req, "فیش حقوقی", actor)


async def process(db, notice_id):
    notice = await db.get(Notice, notice_id, with_for_update=True, populate_existing=True)
    if not notice or notice.is_deleted:
        return 0, 0, 0
    service = LoanService(db)
    receipts = (
        await db.scalars(
            select(Receipt)
            .where(Receipt.notice_id == notice_id, Receipt.loan_result == "pending")
            .order_by(Receipt.employee_id)
        )
    ).all()
    paid = review = duplicates = 0
    for rec in receipts:
        try:
            async with db.begin_nested():
                state, items = await evaluate(service, rec, snapshot(rec), notice.sender_id, True)
                rec.loan_result = state
                await service._enqueue_pushes()
            paid += len(items)
            duplicates += int(state == "duplicate")
            review += int(state not in ("paid", "duplicate", "empty"))
        except Exception:
            import logging

            logging.getLogger(__name__).exception("Payroll reconciliation failed for notice %s", notice_id)
            service = LoanService(db)
            rec.loan_result = "error"
            review += 1
    await db.commit()
    return paid, review, duplicates


async def preserve_manual(db, request_id, installment_id=None):
    query = update(Match).where(Match.request_id == request_id, Match.reversed_at.is_(None))
    if installment_id is not None:
        query = query.where(Match.installment_id == installment_id)
    await db.execute(query.values(manual=True))


async def reverse(db, notice, user):
    service = LoanService(db)
    rows = (
        await db.execute(
            select(Match, Receipt)
            .join(Receipt, Receipt.id == Match.receipt_id)
            .where(Receipt.notice_id == notice.id, Match.reversed_at.is_(None))
            .order_by(Receipt.employee_id, Match.request_id)
        )
    ).all()
    for match, rec in rows:
        req = await service._load_request(match.request_id, lock=True)
        await db.refresh(match, with_for_update=True)
        inst = next(i for i in req.installments if i.id == match.installment_id)
        if req.employee_id != rec.employee_id or req.site_id != rec.loan_site:
            raise ValueError("محدوده وام با فیش سازگار نیست")
        match.reversed_at = now()
        match.reversed_by = user.id
        if match.manual or inst.paid_source != f"receipt:{rec.id}" or inst.paid_at != match.created_at:
            match.manual = True
            if inst.paid_source == f"receipt:{rec.id}":
                inst.paid_source = None
            rec.loan_result = "manual"
            service._event(
                req,
                "payslip_manual",
                user.username,
                user.id,
                f"حذف اطلاعیه {notice.id}، حفظ تصمیم مالی برای قسط {inst.seq}",
            )
            continue
        inst.paid_at = inst.paid_source = None
        if rec.loan_result != "manual":
            rec.loan_result = "reversed"
        service._event(
            req,
            "installment_unpaid",
            user.username,
            user.id,
            f"برگشت قسط {inst.seq}، دوره {match.month}، حذف اطلاعیه {notice.id}",
        )
        service._sync_settled(req, user.username, user.id)


LABELS = {
    "empty": "بدون کسر وام",
    "period": "دوره نامعتبر",
    "format": "ساختار ناقص یا نیاز به فایل اصلی",
    "number": "مبلغ یا مانده ناخوانا",
    "total": "جمع نامعتبر یا مغایر",
    "scope": "شناسه یا سایت نامطمئن",
    "missing": "وام قابل بررسی یافت نشد",
    "due": "سررسید منطبق نیست",
    "amount": "مبلغ متفاوت",
    "balance": "مانده متفاوت",
    "manual": "پرداخت قبلی یا تصمیم مالی",
    "ambiguous": "تطبیق مبهم",
    "duplicate": "فیش تکراری",
    "conflict": "مغایرت با فیش فعال",
    "legacy": "منشأ پرداخت قدیمی نامشخص",
    "paid": "پرداخت شد",
    "ready": "آماده تأیید",
    "reversed": "برگشت خورد",
    "error": "خطای پردازش",
    "pending": "در انتظار بررسی",
    "absent": "فیش حقوقی یافت نشد",
    "empty_due": "قسط در فیش کسر نشده",
    "multiple": "چند فیش برای این ماه، یک اطلاعیه انتخاب کنید",
    "paid_manual": "پرداخت‌شده دستی",
    "paid_auto": "پرداخت‌شده از طریق فیش",
    "unmatched": "ردیف متناظر در فیش یافت نشد",
    "deleted": "اطلاعیه حذف شده",
}
