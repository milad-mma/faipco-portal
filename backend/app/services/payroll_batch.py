"""Finance worklist keyed by portal installments, never by payroll recipients."""

from collections import defaultdict, Counter
import hashlib, json
from sqlalchemy import select, func, or_
from sqlalchemy.orm import selectinload
from app.core import loan_rules as R
from app.core.persian_date import get_current_jalali_year_month
from app.core.payroll_loans import project
from app.models.employee import Employee
from app.models.loan import LoanRequest as Loan, LoanInstallment as Term
from app.models.notice import Notice, NoticeType
from app.models.payroll_receipt import PayrollMatch as Match, PayrollReceipt as Receipt
from app.services.payroll_matching import LABELS, snapshot, assess


def current_month():
    y, m = get_current_jalali_year_month()
    return f"{y:04d}/{m:02d}"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def scoped(site):
    return (
        select(Receipt, Notice.is_deleted)
        .join(Employee, Employee.id == Receipt.employee_id)
        .join(Notice, Notice.id == Receipt.notice_id)
        .where(
            Employee.site_id == site,
            Employee.personnel_code == Receipt.source_personnel_code,
            or_(Receipt.loan_site == site, Receipt.loan_site.is_(None)),
            Notice.notice_type == NoticeType.payroll,
        )
    )


def fingerprint(rec):
    return digest(
        [
            rec.id,
            rec.notice_id,
            rec.employee_id,
            rec.source_personnel_code,
            rec.loan_site,
            rec.loan_data,
            rec.fields_json if not rec.loan_data else None,
        ]
    )


async def ledger(db, site, people, lock=False):
    """Refresh all decision inputs in batches. Writers take employee then loan locks."""
    by_emp = defaultdict(list)
    active = defaultdict(list)
    blocked = set()
    if not people:
        return by_emp, active, blocked, set()
    q = (
        select(Loan)
        .where(
            Loan.site_id == site, Loan.employee_id.in_(people), Loan.status.in_([R.STATUS_ACTIVE, R.STATUS_SETTLED])
        )
        .options(selectinload(Loan.installments), selectinload(Loan.events))
        .order_by(Loan.employee_id, Loan.id)
    )
    if lock:
        q = q.with_for_update(of=Loan).execution_options(populate_existing=True)
    for loan in (await db.scalars(q)).all():
        by_emp[loan.employee_id].append(loan)
    q = (
        select(Match, Receipt.employee_id)
        .join(Receipt, Match.receipt_id == Receipt.id)
        .where(Receipt.employee_id.in_(people), or_(Match.manual.is_(True), Match.reversed_at.is_(None)))
    )
    for match, eid in (await db.execute(q.execution_options(populate_existing=True))).all():
        if match.manual:
            blocked.add(match.installment_id)
        if not match.reversed_at:
            active[eid, match.month].append(match)
    codes = select(Employee.personnel_code).where(Employee.id.in_(people))
    duplicates = set(
        (
            await db.scalars(
                select(Employee.personnel_code)
                .where(Employee.personnel_code.in_(codes))
                .group_by(Employee.personnel_code)
                .having(func.count() > 1)
            )
        ).all()
    )
    return by_emp, active, blocked, duplicates


def decide(rec, data, books, active, blocked, duplicates):
    if rec.loan_site is None and rec.source_personnel_code in duplicates:
        return "scope", []
    return assess(books[rec.employee_id], rec, data, active[rec.employee_id, data["month"]], blocked)


def assignment(rec, data, pairs):
    return dict(
        receipt=rec.id,
        notice=rec.notice_id,
        employee=rec.employee_id,
        check=fingerprint(rec),
        data=data,
        pairs=[[q.id, i.id, i.seq] for q, i in pairs],
    )


async def worklist(db, site, code="", month="", notices=(), history=False, originals=None):
    today = current_month()
    q = (
        select(Employee.id, Employee.personnel_code, Employee.first_name, Employee.last_name)
        .join(Loan, Loan.employee_id == Employee.id)
        .join(Term, Term.request_id == Loan.id)
        .where(
            Employee.site_id == site,
            Loan.site_id == site,
            Term.due_month <= today,
            Loan.status.in_([R.STATUS_ACTIVE, R.STATUS_SETTLED]) if history else Loan.status == R.STATUS_ACTIVE,
            Term.paid_at.is_not(None) if history else Term.paid_at.is_(None),
        )
    )
    if code:
        q = q.where(Employee.personnel_code.startswith(code, autoescape=True))
    periods = sorted(
        set((await db.scalars(q.with_only_columns(Term.due_month, maintain_column_froms=True).distinct())).all()),
        reverse=True,
    )
    if month:
        q = q.where(Term.due_month == month)
    people = {e.id: e for e in (await db.execute(q.distinct())).all()}
    books, active, blocked, duplicates = await ledger(db, site, list(people))
    groups = defaultdict(list)
    for eid, loans in books.items():
        for loan in loans:
            for term in loan.installments:
                m = term.due_month
                if m > today or not R.parse_month(m) or (month and month != m):
                    continue
                if bool(term.paid_at) != history or (not history and loan.status != R.STATUS_ACTIVE):
                    continue
                groups[eid, m].append((loan, term))
    history_sources = {}
    if history and people:
        history_sources = dict(
            (
                await db.execute(
                    select(Match.installment_id, Receipt.notice_id)
                    .join(Receipt, Receipt.id == Match.receipt_id)
                    .where(
                        Receipt.employee_id.in_(list(people)),
                        Receipt.loan_site == site,
                        Match.reversed_at.is_(None),
                        Match.manual.is_(False),
                    )
                )
            ).all()
        )
    sources = defaultdict(list)
    options = {}
    used = set()
    selected = set(notices)
    if people and not history:
        query = (
            scoped(site)
            .add_columns(Notice.title)
            .where(
                Notice.is_deleted.is_(False),
                Receipt.employee_id.in_(list(people)),
                or_(Receipt.loan_month.in_({m for _, m in groups}), Receipt.loan_month.is_(None)),
            )
        )
        async for rec, _, title in await db.stream(
            query.order_by(Receipt.notice_id).execution_options(yield_per=100)
        ):
            d = snapshot(rec)
            key = rec.employee_id, d.get("month")
            if key not in groups:
                continue
            n = rec.notice_id
            opt = options.setdefault(n, dict(id=n, title=title, months=set(), needs_file=False))
            opt["months"].add(key[1])
            legacy = not rec.loan_data and d["state"] == "format"
            opt["needs_file"] |= legacy
            if selected and n not in selected:
                continue
            if legacy and originals and n in originals:
                match = originals[n].get(rec.source_personnel_code)
                if match is None or match.fields != json.loads(rec.fields_json):
                    raise ValueError("فایل اصلی با فیش‌های اطلاعیه انتخاب‌شده مطابقت ندارد")
                used.add(n)
                d = project(match)
            sources[key].append((rec, d))
    if set(originals or {}) != used:
        raise ValueError("برای فایل انتخابی فیش قابل بازبینی پیدا نشد")
    months = {m for n in selected if n in options for m in options[n]["months"]}
    for opt in options.values():
        opt["months"] = sorted(opt["months"])
    rows = []
    actions = []
    for key in sorted(groups, key=lambda k: (k[1], people[k[0]].personnel_code, k[0])):
        eid, m = key
        if selected and m not in months:
            continue
        emp = people[eid]
        found = sources[key]
        rec = None
        data = {"rows": []}
        pairs = []
        status = "absent"
        if len(found) > 1:
            status = "multiple"
        if len(found) == 1:
            rec, data = found[0]
            status, pairs = decide(rec, data, books, active, blocked, duplicates)
            if status == "empty":
                status = "empty_due"
            # An active receipt for another loan cannot mark an unpaid term as paid.
            if status in ("paid", "duplicate"):
                status = "unmatched"
            if pairs:
                actions.append(assignment(rec, data, pairs))
        for loan, term in groups[key]:
            result = status
            source = rec.notice_id if rec else None
            if history:
                source = history_sources.get(term.id)
                result = "paid_auto" if term.paid_source else "paid_manual"
            elif status == "ready" and (loan, term) not in pairs:
                result = "unmatched"
            match = next((i for i, pair in enumerate(pairs) if pair[1].id == term.id), None)
            amounts = data["rows"]
            deducted = (
                amounts[match]
                if match is not None
                else amounts[0] if len(amounts) == 1 and len(groups[key]) == 1 and result != "unmatched" else None
            )
            rows.append(
                dict(
                    id=term.id,
                    loan=loan.id,
                    seq=term.seq,
                    count=len(loan.installments),
                    amount=term.amount,
                    name=f"{emp.first_name} {emp.last_name}",
                    code=emp.personnel_code,
                    month=m,
                    notice=source,
                    deduction=deducted[0] if deducted else None,
                    balance=deducted[1] if deducted else None,
                    expected=sum(i.amount for i in loan.installments if i.seq > term.seq),
                    state=result,
                    label=LABELS[result],
                )
            )
    counts = Counter(r["state"] for r in rows)
    return (
        dict(
            items=rows,
            periods=periods,
            notices=list(options.values()),
            counts=dict(counts),
            labels={k: LABELS[k] for k in counts},
            today=today,
        ),
        actions,
    )


async def commit_batch(db, site, actor, actions):
    from app.services.loan_service import LoanService
    from app.services.payroll_matching import record

    service = LoanService(db)
    notice_ids = sorted({a["notice"] for a in actions})
    employee_ids = sorted({a["employee"] for a in actions})
    ids = [a["receipt"] for a in actions]
    fail = "اطلاعات تغییر کرده است. پیش‌نمایش جدید بگیرید."
    locked = (
        await db.scalars(
            select(Notice.id)
            .where(
                Notice.id.in_(notice_ids), Notice.is_deleted.is_(False), Notice.notice_type == NoticeType.payroll
            )
            .order_by(Notice.id)
            .with_for_update()
        )
    ).all()
    if locked != notice_ids:
        raise ValueError(fail)
    locked = (
        await db.scalars(
            select(Employee.id)
            .where(Employee.id.in_(employee_ids), Employee.site_id == site)
            .order_by(Employee.id)
            .with_for_update()
        )
    ).all()
    if locked != employee_ids:
        raise ValueError(fail)
    receipts = {
        r.id: r
        for r in (
            await db.scalars(
                scoped(site)
                .where(Receipt.id.in_(ids))
                .order_by(Receipt.id)
                .with_for_update(of=Receipt)
                .execution_options(populate_existing=True)
            )
        ).all()
    }
    if len(receipts) != len(ids):
        raise ValueError(fail)
    books, active, blocked, duplicates = await ledger(db, site, employee_ids, True)
    validated = []
    seen = set()
    for action in actions:
        rec = receipts[action["receipt"]]
        data = action["data"]
        key = rec.employee_id, data["month"]
        if key in seen or data["month"] > current_month():
            raise ValueError(fail)
        seen.add(key)
        state, pairs = decide(rec, data, books, active, blocked, duplicates)
        if state != "ready" or not pairs or assignment(rec, data, pairs) != action:
            raise ValueError(fail)
        validated.append((rec, data, pairs))
    for rec, data, pairs in validated:
        rec.loan_site = site
        rec.loan_data = json.dumps(data)
        rec.loan_month = data["month"]
        rec.loan_result = "paid"
        record(service, rec, data, pairs, actor)
    await db.flush()
    await service._commit()
    return sum(len(pairs) for _, _, pairs in validated)
