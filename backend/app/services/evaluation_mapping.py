"""Resolve reusable form choices and reviewers in batches, independent of headcount."""
from collections import defaultdict
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select, insert

from app.core.evaluation_rules import resolve_evaluation_target_ids
from app.models.employee import Employee as E, Department as D
from app.models.site import Site
from app.models.evaluation import (
    EvaluationManager as Manager, EvaluationManagerAssignment as Managed,
    EvaluationDepartmentSupervisor as Supervisor, EvaluationShiftLead as Lead,
    EvaluationShiftAssignment as Shift,
)
from app.models.evaluation_content import (
    EvaluationForm as Form, EvaluationFormRule as Rule, EvaluationFormStatus,
    EvaluationPeriodMember as Member, EvaluationPeriod, EvaluationPeriodStatus,
)
from app.models.evaluation_process import EvaluationAssignment as Assignment
from app.services.evaluation_exemption_service import delegated_sites, scoped_exemptions, SCOPE_FULL


def position_key(dept, code, title):
    if not dept:
        return None
    if code and code.strip():
        return f"p:{dept}:c:{code.strip()}"
    normalized = " ".join((title or "").replace("ي", "ی").replace("ك", "ک").split())
    return f"p:{dept}:t:{normalized}" if normalized else None


async def reviewers(db, people, full_exempt):
    """Use the existing role precedence without querying once per person."""
    members, leads, assigned, shifts = (defaultdict(set) for _ in range(4))
    managers, supervisors, lead_roles, targets = (defaultdict(list) for _ in range(4))
    for emp in people.values():
        members[emp.department_id].add(emp.id)
    ids = {eid for eid, emp in people.items() if emp.is_enabled and eid not in full_exempt}
    taken = set()
    query = select(Manager.employee_id, Manager.id, Managed.target_employee_id).join(
        Managed, Managed.manager_id == Manager.id)
    for eid, mid, target in await db.execute(query):
        if target in people:
            taken.add(target)
            if eid in ids:
                if mid not in managers[eid]:
                    managers[eid].append(mid)
                targets[mid].append(target)
    for eid, dept in await db.execute(select(Supervisor.employee_id, Supervisor.department_id)):
        if eid in ids:
            supervisors[eid].append(dept)
    query = select(Lead.id, Lead.department_id, Lead.employee_id, Shift.employee_id).outerjoin(
        Shift, Shift.shift_lead_id == Lead.id)
    for lid, dept, eid, target in await db.execute(query):
        if dept in members:
            leads[dept].add(eid)
            if target:
                assigned[dept].add(target)
        if eid in ids:
            if lid not in lead_roles[eid]:
                lead_roles[eid].append(lid)
            if target:
                shifts[lid].add(target)
    unassigned = {d: members[d] - leads[d] - assigned[d] for d in leads}
    result = defaultdict(set)
    for eid in managers.keys() | supervisors.keys() | lead_roles.keys():
        for target in resolve_evaluation_target_ids(
            eid, managers[eid], targets, supervisors[eid], lead_roles[eid], leads, members,
            shifts, unassigned, taken,
        ):
            if target in people and (people[target].site_id == people[eid].site_id or target in taken):
                result[target].add(eid)
    return result


async def load_people(db, sites, incoming=()):
    stmt = select(E.id, E.site_id, E.department_id, E.position_code, E.position_title, E.first_name,
                  E.last_name, E.personnel_code, E.is_enabled, D.name.label("department")).outerjoin(
        D, (D.id == E.department_id) & (D.site_id == E.site_id)
    ).where(E.is_active.is_(True), (E.site_id.in_(sites) | E.id.in_(incoming))).order_by(D.name, E.position_title, E.last_name, E.id)
    return {e.id: e for e in await db.execute(stmt)}


async def mapping(db, site_id, *, lock=False, preview=False):
    stmt = select(Site.id, Site.name).where(Site.is_active.is_(True)).order_by(Site.id)
    if site_id is not None:
        stmt = stmt.where(Site.id == site_id)
    sites = dict((await db.execute(stmt.with_for_update() if lock else stmt)).all())
    if not sites:
        raise HTTPException(404, "سایت فعال یافت نشد.")
    owners = await delegated_sites(db)
    people = await load_people(db, sites, [i for i, site in owners.items() if site in sites])
    scopes = await scoped_exemptions(db)
    full = {e.id for e in people.values() if scopes.get((e.site_id, e.id)) == SCOPE_FULL}
    names = dict((await db.execute(select(Site.id, Site.name))).all())
    forms_stmt = select(Form.id, Form.title, Form.version, Form.site_id).where(
        Form.status == EvaluationFormStatus.active, Form.site_id.is_(None) | Form.site_id.in_(sites)
    ).order_by(Form.title, Form.id)
    forms = {f.id: f for f in await db.execute(forms_stmt.with_for_update(read=True) if lock else forms_stmt)}
    rules = {(r.site_id, r.key): r for r in await db.scalars(select(Rule).where(Rule.site_id.in_(sites)))}
    labels, rows = {}, []
    for e in people.values():
        sid = owners.get(e.id, e.site_id)
        external = sid != e.site_id
        outgoing = sid not in sites
        if outgoing and preview:
            continue
        dept = e.department_id if e.department else None
        key = position_key(dept, e.position_code, e.position_title)
        if external and not outgoing:
            key = None
        personal = f"e:{e.id}"
        name = f"{e.first_name} {e.last_name}"
        title = e.position_title or e.position_code or "بدون سمت"
        if key:
            labels[key] = f"{e.department} / {title}"
        labels[personal] = f"{name} ({e.personnel_code})"
        chosen = None if outgoing else rules.get((sid, personal)) or rules.get((sid, key))
        form = forms.get(chosen.form_id) if chosen else None
        if form and form.site_id not in (None, sid):
            form = None
        rows.append(dict(id=e.id, name=name, code=e.personnel_code, site=names[e.site_id], dept=dept, owner=sid,
                         owner_name=names[sid], outgoing=outgoing, incoming=external and not outgoing,
                         department=e.department or "بدون واحد", key=key, title=title, position=e.position_code,
                         personal=personal, exempt=(sid,e.id) in scopes, form=form.id if form else None))
    if preview:
        by_target = await reviewers(db, people, full)
        for row in rows:
            row["reviewers"] = sorted(i for i in by_target[row["id"]] if people[i].site_id == row["owner"]) if not row["exempt"] else []
        return rows
    return dict(people=rows, rules={r.key: r.form_id for r in rules.values()},
                unused={r.key: r.label for r in rules.values() if r.key not in labels},
                forms=[dict(id=f.id, title=f"{f.title} · نسخه {f.version}") for f in forms.values()]), labels, rules


async def save_rules(db, site_id, changes):
    data, labels, rules = await mapping(db, site_id, lock=True)
    valid = {f["id"] for f in data["forms"]}
    protected = {e["personal"] for e in data["people"] if e["outgoing"]}
    for key, fid in changes.items():
        if key in protected:
            raise HTTPException(409, "فرم شخصی را در سایت مسئول ارزیابی انتخاب کنید.")
        rule = rules.get((site_id, key))
        if fid is None:
            if rule:
                await db.delete(rule)
            continue
        if key not in labels or fid not in valid:
            raise HTTPException(409, "سمت، پرسنل یا فرم فعال تغییر کرده است. فهرست را دوباره دریافت کنید.")
        if rule:
            rule.form_id, rule.label = fid, labels[key]
        else:
            db.add(Rule(site_id=site_id, key=key, form_id=fid, label=labels[key]))
    await db.commit()


async def create_with_members(db, values, user_id):
    rows = await mapping(db, values["site_id"], lock=True, preview=True)
    roster = [r for r in rows if not r["exempt"]]
    missing = [r for r in roster if not r["form"]]
    if missing:
        raise HTTPException(409, f"{len(missing)} نفر فرم فعال ندارند. ابتدا تخصیص فرم‌ها را کامل کنید.")
    if not roster:
        raise HTTPException(409, "برای این دوره پرسنل مشمول ارزیابی وجود ندارد.")
    now = datetime.now(timezone.utc)
    for field in ("start_date", "end_date"):
        if values[field].tzinfo is None:
            values[field] = values[field].replace(tzinfo=timezone.utc)
    if values["end_date"] <= now:
        status = EvaluationPeriodStatus.closed
    elif values["start_date"] <= now:
        status = EvaluationPeriodStatus.active
    else:
        status = EvaluationPeriodStatus.scheduled
    period = EvaluationPeriod(**values, status=status, fixed_roster=True, created_by_user_id=user_id)
    db.add(period)
    await db.flush()
    await db.execute(insert(Member), [dict(period_id=period.id, employee_id=r["id"], form_id=r["form"], owner_site_id=r["owner"]) for r in roster])
    pairs = [dict(period_id=period.id, target_employee_id=r["id"], evaluator_employee_id=eid, form_id=r["form"])
             for r in roster for eid in r["reviewers"]]
    if pairs:
        await db.execute(insert(Assignment), pairs)
    await db.commit()
    await db.refresh(period)
    period.assignments_total = len(pairs)
    return period


async def fill_missing(db, period_id):
    """Fill gaps using the original period roster, without replacing existing evaluations."""
    period = await db.scalar(select(EvaluationPeriod).where(EvaluationPeriod.id == period_id).with_for_update())
    if not period or not period.fixed_roster or period.is_disabled or period.incomplete_closed or period.status not in (
        EvaluationPeriodStatus.scheduled, EvaluationPeriodStatus.active, EvaluationPeriodStatus.draft
    ):
        raise HTTPException(409, "برای این دوره امکان تکمیل ارزیاب وجود ندارد.")
    rows = {r["id"]:r for r in await mapping(db, period.site_id, preview=True)}
    members = await db.execute(select(Member.employee_id, Member.form_id, Member.owner_site_id).where(
        Member.period_id == period_id, Member.employee_id.not_in(
            select(Assignment.target_employee_id).where(Assignment.period_id == period_id))))
    pairs, remaining = [], 0
    for target, fid, owner in members:
        row = rows.get(target)
        if not row or (owner is not None and row["owner"] != owner):
            remaining += 1
            continue
        if row["exempt"]:
            continue
        if not row["reviewers"]:
            remaining += 1
        for reviewer in row["reviewers"]:
            pairs.append(dict(period_id=period_id, target_employee_id=target,
                              evaluator_employee_id=reviewer, form_id=fid))
    if pairs:
        await db.execute(insert(Assignment), pairs)
    await db.commit()
    return dict(created=len(pairs), remaining=remaining)


async def promote_position_keys(db, site_id, previous):
    """When codes first arrive, only promote an unambiguous title in the same department."""
    rules = {r.key: r for r in await db.scalars(select(Rule).where(Rule.site_id == site_id).with_for_update())}
    if not rules:
        return
    candidates = defaultdict(set)
    for dept, code, title in await db.execute(select(E.department_id, E.position_code, E.position_title).where(
            E.site_id == site_id, E.is_active.is_(True))):
        old = position_key(dept, None, title)
        if old in rules and old in previous:
            candidates[old].add(position_key(dept, code, title))
    for old, keys in candidates.items():
        if len(keys) == 1:
            new = next(iter(keys))
            if new and new not in rules:
                rules[old].key = new
                rules[new] = rules[old]
