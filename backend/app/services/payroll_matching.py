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


def prior_state(inst, previous):
    """Snapshot only the authority being replaced; never infer a manual payment from the amount."""
    return dict(
        paid_at=inst.paid_at.isoformat() if inst.paid_at else None,
        source=inst.paid_source,
        manual=inst.manual_override,
        match=previous.id if previous else None,
        overridden=bool(previous and previous.manual),
    )


def resolve(requests, rec, data, active, blocked, replace=False, include_new=True, choices=None):
    """Resolve each term independently. A row is automatic only if unique in both directions."""
    from collections import Counter

    choices = choices or {}
    month = data.get("month")
    status = {}
    options = {}
    pairs = []
    terms = []
    for req in requests:
        due = [i for i in req.installments if i.due_month == month]
        for inst in due:
            if len(due) != 1:
                status[inst.id] = "ambiguous"
                continue
            terms.append((req, inst))
            if data["state"] != "ready":
                status[inst.id] = "empty_due" if data["state"] == "empty" else data["state"]
                continue
            balance = sum(i.amount for i in req.installments if i.seq > inst.seq)
            same = [j for j, (amount, b) in enumerate(data["rows"], 1) if amount == inst.amount]
            options[inst.id] = [j for j in same if data["rows"][j - 1][1] == balance]
            if not options[inst.id]:
                status[inst.id] = "balance" if same else "amount"
    owners = Counter(n for candidates in options.values() for n in candidates)
    current = {m.installment_id: m for m in active}
    occupied = {m.row_no: m.installment_id for m in active if m.receipt_id == rec.id}
    claimed = set()
    for req, inst in terms:
        candidates = options.get(inst.id, [])
        if not candidates:
            continue
        old = current.get(inst.id)
        source = getattr(inst, "paid_source", None)
        events = getattr(req, "events", [])
        manual_cancel = any(
            e.action == "installment_unpaid" and e.actor_user_id and f"({month})" in (e.note or "") for e in events
        )
        if old and not old.manual and old.receipt_id == rec.id:
            status[inst.id] = "paid"
            continue
        if source and not old:
            status[inst.id] = "legacy"
            continue
        if old and not old.manual and (source != f"receipt:{old.receipt_id}" or inst.paid_at != old.created_at):
            status[inst.id] = "legacy"
            continue
        if old and not old.manual:
            kind = "other_receipt"
        elif inst.paid_at:
            kind = "manual_paid"
        elif old or getattr(inst, "manual_override", False) or inst.id in blocked or manual_cancel:
            kind = "manual_cancel"
        elif req.status != R.STATUS_ACTIVE:
            status[inst.id] = "manual_cancel"
            continue
        else:
            kind = "new"
        if kind != "new" and not replace:
            status[inst.id] = kind
            continue
        if kind == "new" and not include_new:
            status[inst.id] = "not_selected"
            continue
        selected = choices.get(str(inst.id))
        if selected is not None:
            if selected not in candidates:
                raise ValueError("ردیف انتخابی با مبلغ و مانده قسط سازگار نیست")
            n = selected
        elif len(candidates) == 1 and owners[candidates[0]] == 1:
            n = candidates[0]
        else:
            status[inst.id] = "ambiguous"
            continue
        if n in claimed or occupied.get(n, inst.id) != inst.id:
            if selected is not None:
                raise ValueError("هر ردیف فیش فقط برای یک قسط قابل استفاده است")
            status[inst.id] = "used"
            continue
        amount, balance = data["rows"][n - 1]
        other = [
            m
            for m in active
            if m.installment_id != inst.id
            and m.installment_id not in {i.id for _, i, *_ in pairs}
            and (m.amount, m.balance) == (amount, balance)
        ]
        if len(other) + sum(data["rows"][j - 1] == [amount, balance] for j in claimed) >= len(candidates):
            status[inst.id] = "used"
            continue
        claimed.add(n)
        status[inst.id] = "ready" if kind == "new" else "replace"
        pairs.append((req, inst, n, old, kind))
    return status, options, pairs


def plan(requests, data, blocked):
    """Compatibility summary for the original rule tests."""
    if not requests:
        return "missing", []
    states, _, pairs = resolve(requests, None, data, [], blocked)
    reason = next(iter(states.values()), "due")
    return ("ready" if pairs else "manual" if reason == "manual_cancel" else reason), [(q, i) for q, i, *_ in pairs]


async def evaluate(service, rec, data, actor, apply=False):
    db = service.db
    month = data.get("month")
    if data["state"] != "ready":
        return data["state"], []
    from app.core.persian_date import get_current_jalali_year_month

    year, current = get_current_jalali_year_month()
    if month and month > f"{year:04d}/{current:02d}":
        return "due", []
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
    details = [[q.id, i.id, i.seq] for q, i, *_ in pairs]
    if not apply or not pairs:
        return state, details
    states, _, _ = resolve(requests, rec, data, active, blocked)
    partial = any(v not in ("ready", "paid") for v in states.values())
    await record(service, rec, data, pairs, actor)
    await db.flush()
    return ("partial" if partial else "paid"), details


def assess(requests, rec, data, active, blocked):
    if data["state"] != "ready":
        return data["state"], []
    states, _, pairs = resolve(requests, rec, data, active, blocked)
    if pairs:
        return "ready", pairs
    if (
        len(active)
        and all(not m.manual for m in active)
        and sorted((m.amount, m.balance) for m in active) == sorted(map(tuple, data["rows"]))
    ):
        return ("paid" if all(m.receipt_id == rec.id for m in active) else "duplicate"), []
    return next(iter(states.values()), "missing" if not requests else "due"), []


async def record(service, rec, data, pairs, actor):
    db = service.db
    month = data["month"]
    for req, inst, n, old, kind in pairs:
        amount, balance = data["rows"][n - 1]
        stamp = now()
        saved = prior_state(inst, old) if kind != "new" else None
        if old:
            old.reversed_at = stamp
            old.reversed_by = actor
            await db.flush()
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
                prior_decision=json.dumps(saved) if saved else None,
            )
        )
        inst.manual_override = False
        inst.paid_at = stamp
        inst.paid_source = f"receipt:{rec.id}"
        text = f"قسط {inst.seq}، دوره {month}، اطلاعیه {rec.notice_id}، فیش {rec.id}، ردیف {n}"
        if saved:
            text += f"؛ جایگزینی با تأیید مالی ({LABELS[kind]})"
        service._event(req, "payslip_replaced" if saved else "installment_paid", "فیش حقوقی", actor, text)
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


async def restoration(db, match):
    """Walk past superseded notices that were subsequently deleted."""
    prior = match.prior_decision
    visited = set()
    while prior:
        saved = json.loads(prior)
        mid = saved["match"]
        if not mid or saved["overridden"]:
            return saved, None
        if mid in visited:
            raise ValueError("زنجیره جایگزینی نامعتبر است")
        visited.add(mid)
        previous, deleted = (
            await db.execute(
                select(Match, Notice.is_deleted)
                .join(Receipt, Receipt.id == Match.receipt_id)
                .join(Notice, Notice.id == Receipt.notice_id)
                .where(
                    Match.id == mid,
                    Match.installment_id == match.installment_id,
                    Match.request_id == match.request_id,
                )
                .execution_options(populate_existing=True)
            )
        ).one()
        if not deleted:
            return saved, previous
        prior = previous.prior_decision
    return {}, None


async def reverse(db, notice, user):
    service = LoanService(db)
    # A concurrent removal of a superseded source must serialize with restoration.
    people = (
        select(Receipt.employee_id)
        .join(Match, Match.receipt_id == Receipt.id)
        .where(Receipt.notice_id == notice.id)
    )
    await db.execute(select(Employee.id).where(Employee.id.in_(people)).order_by(Employee.id).with_for_update())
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
        saved, previous = await restoration(db, match)
        inst.paid_at = datetime.fromisoformat(saved["paid_at"]) if saved.get("paid_at") else None
        inst.paid_source = saved.get("source") if not saved.get("overridden") else None
        inst.manual_override = saved.get("manual")
        if previous:
            await db.flush()
            previous.reversed_at = previous.reversed_by = None
        if saved:
            service._event(
                req,
                "payslip_restored",
                user.username,
                user.id,
                f"بازیابی وضعیت قبلی قسط {inst.seq} پس از حذف اطلاعیه {notice.id}، "
                + ("پرداخت شده" if inst.paid_at else "پرداخت نشده"),
            )
            rec.loan_result = "restored"
            service._sync_settled(req, user.username, user.id)
            continue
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
    "restored": "بازیابی تصمیم قبلی",
    "period": "دوره نامعتبر",
    "format": "ساختار ناقص یا نیاز به فایل اصلی",
    "number": "مبلغ یا مانده ناخوانا",
    "total": "جمع نامعتبر یا مغایر",
    "scope": "شناسه یا سایت نامطمئن",
    "missing": "وام قابل بررسی یافت نشد",
    "due": "سررسید منطبق نیست",
    "amount": "هیچ ردیف هم‌مبلغی در فیش نیست",
    "balance": "مبلغ برابر، مانده متفاوت",
    "manual": "تصمیم دستی محفوظ است",
    "manual_paid": "پرداخت دستی مالی",
    "manual_cancel": "لغو دستی پرداخت",
    "other_receipt": "پرداخت از فیش دیگر",
    "replace": "آماده جایگزینی با تأیید مالی",
    "not_selected": "ثبت جدید انتخاب نشده",
    "used": "ردیف برای قسط دیگری استفاده شده",
    "ambiguous": "تطبیق مبهم",
    "duplicate": "فیش تکراری",
    "conflict": "مغایرت با فیش فعال",
    "legacy": "منشأ پرداخت قدیمی نامشخص",
    "paid": "پرداخت شد",
    "partial": "اقساط منطبق ثبت شد، سایر اقساط نیاز به بررسی دارند",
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
