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
from app.services.payroll_matching import LABELS, snapshot, resolve, prior_state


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


def decide(rec, data, books, active, blocked, duplicates, replace, include_new, choices):
    if rec.loan_site is None and rec.source_personnel_code in duplicates:
        return {}, {}, []
    return resolve(
        books[rec.employee_id],
        rec,
        data,
        active[rec.employee_id, data["month"]],
        blocked,
        replace,
        include_new,
        choices,
    )


def assignment(rec, data, pairs, replace, include_new, choices):
    local = {str(i.id): choices[str(i.id)] for _, i, *_ in pairs if str(i.id) in choices}
    return dict(
        receipt=rec.id,
        notice=rec.notice_id,
        employee=rec.employee_id,
        check=fingerprint(rec),
        data=data,
        replace=replace,
        include_new=include_new,
        choices=local,
        pairs=[
            [
                q.id,
                i.id,
                i.seq,
                n,
                kind,
                digest(
                    [
                        prior_state(i, old),
                        q.status,
                        sorted(
                            e.id
                            for e in q.events
                            if e.action
                            in (
                                "installment_paid",
                                "installment_unpaid",
                                "payslip_restored",
                                "payslip_replaced",
                                "settled",
                            )
                        ),
                    ]
                ),
            ]
            for q, i, n, old, kind in pairs
        ],
    )


def titles(rec, size):
    # Display-only. Neither assignment nor row identity uses the loan title.
    if not rec or not size:
        return []
    try:
        fields = [r for r in json.loads(rec.fields_json) if r.get("section") == "وام"]
        names = [r.get("value") for r in fields if r.get("label") == "نام وام"]
        if len(names) != size or "مانده" in names:
            names = [r.get("label") for r in fields if r.get("label") != "نام وام"]
        return names if len(names) == size else []
    except (ValueError, TypeError, AttributeError):
        return []


async def worklist(
    db,
    site,
    code="",
    month="",
    notices=(),
    history=False,
    originals=None,
    replace=False,
    include_new=True,
    choices=None,
):
    choices = choices or {}
    replace = replace and not history
    today = current_month()
    q = (
        select(Employee.id, Employee.personnel_code, Employee.first_name, Employee.last_name)
        .join(Loan, Loan.employee_id == Employee.id)
        .join(Term, Term.request_id == Loan.id)
        .where(
            Employee.site_id == site,
            Loan.site_id == site,
            Term.due_month <= today,
            (
                Loan.status.in_([R.STATUS_ACTIVE, R.STATUS_SETTLED])
                if history or replace
                else Loan.status == R.STATUS_ACTIVE
            ),
            Term.paid_at.is_not(None) if history else True if replace else Term.paid_at.is_(None),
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
                if not replace and (
                    bool(term.paid_at) != history or (not history and loan.status != R.STATUS_ACTIVE)
                ):
                    continue
                groups[eid, m].append((loan, term))
    history_sources = {}
    if (history or replace) and people:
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
        states = {}
        candidates = {}
        status = "multiple" if len(found) > 1 else "absent"
        if len(found) == 1:
            rec, data = found[0]
            status = "scope"
            states, candidates, pairs = decide(
                rec, data, books, active, blocked, duplicates, replace, include_new, choices
            )
            if pairs:
                actions.append(assignment(rec, data, pairs, replace, include_new, choices))
        names = titles(rec, len(data["rows"]))
        for loan, term in groups[key]:
            result = states.get(term.id, status)
            source = rec.notice_id if rec else None
            if history:
                source = history_sources.get(term.id)
                result = "paid_auto" if term.paid_source else "paid_manual"
            matched = next((p for p in pairs if p[1].id == term.id), None)
            chosen = matched[2] if matched else None
            possible = candidates.get(term.id, [])
            amounts = data["rows"]
            deducted = amounts[chosen - 1] if chosen else amounts[possible[0] - 1] if len(possible) == 1 else None
            if not deducted and len(amounts) == 1 and len(groups[key]) == 1:
                deducted = amounts[0]
            details = []
            old = next((a for a in active[key] if a.installment_id == term.id), None)
            for n, (amount, balance) in enumerate(amounts, 1):
                used = any(
                    a.receipt_id == rec.id and a.row_no == n and a.installment_id != term.id for a in active[key]
                )
                details.append(
                    dict(
                        row=n,
                        name=names[n - 1] if names else None,
                        amount=amount,
                        balance=balance,
                        fits=n in possible,
                        used=used,
                        selected=chosen == n,
                    )
                )
            rows.append(
                dict(
                    id=term.id,
                    details=details,
                    prior=matched[4] if matched else None,
                    prior_notice=history_sources.get(term.id),
                    is_paid=bool(term.paid_at),
                    receipt=rec.id if rec else None,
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
    if choices and set(choices) != {k for a in actions for k in a["choices"]}:
        raise ValueError("وضعیت ردیف انتخابی تغییر کرد. انتخاب‌ها را بررسی کنید")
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
        flags = (action["replace"], action["include_new"], action["choices"])
        states, _, pairs = decide(rec, data, books, active, blocked, duplicates, *flags)
        if not pairs or assignment(rec, data, pairs, *flags) != action:
            raise ValueError(fail)
        partial = any(v not in ("ready", "replace", "paid") for v in states.values())
        validated.append((rec, data, pairs, partial))
    for rec, data, pairs, partial in validated:
        rec.loan_site = site
        rec.loan_data = json.dumps(data)
        rec.loan_month = data["month"]
        rec.loan_result = "partial" if partial else "paid"
        await record(service, rec, data, pairs, actor)
    await db.flush()
    await service._commit()
    return sum(len(pairs) for _, _, pairs, _ in validated)
