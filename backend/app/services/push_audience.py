"""Narrow queued recipients using current domain permissions, never expand them.

Legacy generic jobs have no structured event identity. Do not infer ownership
from their text or replay them. New workflow/HR events have explicit keys.
"""
from sqlalchemy import or_, select
from app.core.permission_grants import grants_subquery
from app.models.user import User
from app.models.employee import Employee


async def _granted(db, ids, codes, site_id=None, *, any_site=False, superuser=False, global_only=False):
    g = grants_subquery()
    condition = g.c.code.in_(codes)
    if not any_site:
        scope = g.c.site_id.is_(None)
        if site_id is not None and not global_only:
            scope = scope | (g.c.site_id == site_id)
        condition = condition & scope
    permission = User.id.in_(select(g.c.user_id).where(condition))
    if superuser:
        permission = or_(permission, User.is_superuser.is_(True))
    return set((await db.execute(select(User.id).where(User.id.in_(ids), permission))).scalars().all())


async def _employee_users(db, ids, employee_ids):
    return set((await db.execute(select(User.id).where(User.id.in_(ids),
        User.employee_id.in_(set(employee_ids) - {None})))).scalars().all())


async def restrict_business_audience(db, job):
    ids = set(job.user_ids or [])
    if not ids:
        return ids
    parts = job.key.split(":", 4)
    if len(parts) != 5 or parts[0] != "dispatch":
        return ids
    _, module, object_id, event_id, kind = parts
    if module == "certificate":
        from app.models.certificate import Certificate
        if not object_id.isdigit() or not event_id.isdigit():
            return set()
        request = await db.get(Certificate, int(object_id))
        if not request or not 1 <= int(event_id) <= len(request.history):
            return set()
        # Do not send queued ready-for-pickup messages from the old HQ workflow.
        if (kind=="issued" and request.history[int(event_id)-1].get("stage")=="issueHQ"):
            return set()
        required_site=None
        later=request.history[int(event_id):]
        if kind in {"pending","transit","review"}:
            states={"pending":{"pending","issued"},"transit":{"transit"},"review":{"void_pending"}}
            if (request.state not in states[kind] or request.commitment=="void"
                or any(h["action"] not in ("transfer","active","settled") for h in later)):
                return set()
            employees=request.actors
            if getattr(request,"route",None):
                step=request.route[0]
                required_site=(request.site_id if step["key"] in {"issue","receive","delivery","hr","manager","voidReview"} else step.get("site"))
        else:
            if kind not in {"returned","rejected","issued","delivered","void","denied"}:
                return set()
            if kind=="denied":
                if request.history[int(event_id)-1]["action"]!="deny_void":return set()
            elif kind != ("void" if request.commitment == "void" else request.state):
                return set()
            if any(h["action"] not in ("transfer","active","settled") for h in later):
                return set()
            employees = [request.employee_id]
        query=select(User.id).join(Employee,Employee.id==User.employee_id).where(
            User.id.in_(ids),User.is_active,Employee.id.in_(employees),Employee.is_active,Employee.is_enabled)
        if required_site:
            query=query.where(Employee.site_id==required_site)
        return set(await db.scalars(query))
    if module == "evaluation" and kind == "catchup":
        from app.services.evaluation_alerts import retry_audience
        return await retry_audience(db, job, ids)
    if module == "login_security":
        return await _granted(db, ids, ("system.login_security",), any_site=True, superuser=True)
    if module == "careers":
        from app.models.careers import CareerApplication, CareerOpening
        from app.services.career_access import recipients
        case = await db.get(CareerApplication, int(object_id))
        if case is None:
            return set()
        opening = await db.get(CareerOpening, case.opening_id) if case.opening_id else None
        return ids & await recipients(db, opening)
    if module == "insurance" and kind == "left":
        return await _granted(db, ids, ("insurance.view", "insurance.manage"),
                              int(object_id) if object_id != "None" else None)
    if module == "photo":
        from app.models.profile_photo import ProfilePhotoRequest
        req = await db.get(ProfilePhotoRequest, int(object_id))
        if req is None or req.status != event_id:
            return set()
        if event_id == "pending":
            return await _granted(db, ids, ("photo.approve",), req.site_id)
        return await _employee_users(db, ids, [req.employee_id])
    if module == "family" and kind == "hr_submitted":
        from app.models.family import FamilyProfile, FamilySiteSetting
        profile = await db.get(FamilyProfile, int(object_id))
        if profile is None or profile.status != "pending":
            return set()
        employee = await db.get(Employee, profile.employee_id)
        if employee is None:
            return set()
        hr = (await db.execute(select(FamilySiteSetting.hr_employee_id).where(
            FamilySiteSetting.site_id == employee.site_id))).scalar_one_or_none()
        return await _employee_users(db, ids, [hr])
    if module == "feedback":
        from app.models.feedback import FeedbackMessage
        feedback = await db.get(FeedbackMessage, int(object_id))
        if feedback is None or feedback.is_deleted:
            return set()
        if kind in {"referral", "referral_follow"}:
            from app.services.feedback_referrals import delivery_users
            return await delivery_users(db, feedback, ids, event_id)
        if kind == "reply":
            return ids & {feedback.sender_id}
        site = (await db.execute(select(Employee.site_id).join(User, User.employee_id == Employee.id)
                .where(User.id == feedback.sender_id))).scalar_one_or_none()
        allowed = await _granted(db, ids, ("feedback.view", "feedback.reply", "feedback.view_all"), site)
        return allowed - {feedback.sender_id}
    if module in ("advance", "loan"):
        from app.models.advance import AdvanceRequest, AdvanceSettings
        from app.models.loan import LoanRequest, LoanRequestGuarantor, LoanSiteSettings
        model, settings_model = ((AdvanceRequest, AdvanceSettings) if module == "advance"
                                 else (LoanRequest, LoanSiteSettings))
        req = await db.get(model, int(object_id))
        if req is None:
            return set()
        if kind == "approver_pending":
            if req.status != "in_review" or req.current_approver_employee_id is None:
                return set()
            direct = await _employee_users(db, ids, [req.current_approver_employee_id])
            if direct == ids:
                return direct
            # Only query KaraWeb for delegated accounts that were original recipients.
            from app.services.kara_substitute import substitute_of
            substitute = await substitute_of(db, settings_model, req.site_id, req.current_approver_employee_id)
            if substitute == req.employee_id:
                substitute = None
            return direct | await _employee_users(db, ids - direct, [substitute])
        if module == "loan" and kind == "guarantor_requested":
            if req.status != "in_review":
                return set()
            employees = (await db.execute(select(LoanRequestGuarantor.employee_id).where(
                LoanRequestGuarantor.request_id == req.id,
                LoanRequestGuarantor.status == "pending"))).scalars().all()
            return await _employee_users(db, ids, employees)
        return await _employee_users(db, ids, [req.employee_id])
    return ids


async def restrict_delivery_audience(db, job, ids, now):
    """Check time-sensitive domain state just before contacting the provider.

    The original account snapshot is never expanded. For KaraWeb, reuse the
    read-only, site-scoped cartable/own-request queries and their delegate rules;
    do not guess a current approver from old notification text. No KaraWeb write.
    A connection failure propagates to the dispatcher's bounded retry; it is not
    treated as authorization or as a terminal absence of the request.
    """
    if not ids:
        return set()
    _, module, object_id, event_id, kind = job.key.split(":", 4)
    if module == "leave":
        if not object_id.isdigit():
            # Historical events without a request ID cannot be safely replayed.
            return set()
        site_id, separator, _ = event_id.partition(".")
        if not separator or not site_id.isdigit():
            return set()
        from app.services.leave_request_service import LeaveRequestService
        service = LeaveRequestService(db)
        if kind.startswith("cancel_"):
            from app.models.leave_request import LeaveReceipt
            parts = event_id.split(".")
            if len(parts) != 3 or not all(k.isdigit() for k in parts):
                return set()
            site,seq,target = map(int,parts)
            rec = await db.get(LeaveReceipt,(site,int(object_id)))
            if (not rec or not rec.history or seq != len(rec.history)
                    or kind != "cancel_"+rec.history[-1]["stage"]
                    or target not in (rec.employee_id,rec.reviewer_id)):
                return set()
            recipient = await db.get(Employee,target)
            if not recipient or not recipient.is_active or not recipient.is_enabled:
                return set()
            if site not in await service._same_source_site_ids(recipient.site_id):
                return set()
            if target == rec.employee_id:
                rows = await service.list_my_requests(recipient,request_id=int(object_id))
            else:
                rows = await service.list_pending_for_approver(recipient,request_id=int(object_id))
            if not any(r.get("cancellation_stage")==rec.history[-1]["stage"] for r in rows):
                return set()
            return set(await db.scalars(select(User.id).where(User.id.in_(ids),User.is_active,User.employee_id==target)))
        users = (await db.execute(select(User.id, Employee).join(Employee, Employee.id == User.employee_id)
            .where(User.id.in_(ids), Employee.site_id == int(site_id)))).all()
        allowed = set()
        for user_id, employee in users:
            if kind in ("approver_pending", "hr_pending"):
                rows = await service.list_pending_for_approver(employee, request_id=int(object_id))
                valid = any(str(r["request_id"]) == object_id and r["status"] == "pending"
                            and not r.get("cancellation_sequence") and (kind != "hr_pending" or r.get("awaiting_hr")) for r in rows)
            else:
                rows = await service.list_my_requests(employee, request_id=int(object_id))
                expected = {"approved": "approved", "rejected": "rejected",
                            "forgotten_approved": "approved", "forgotten_rejected": "rejected",
                            "forgotten_supervisor": "pending"}.get(kind)
                valid = any(str(r["request_id"]) == object_id and r["status"] == expected
                            and (kind != "forgotten_supervisor" or r.get("awaiting_hr")) for r in rows)
            if valid:
                allowed.add(user_id)
        return allowed
    if module == "evaluation" and kind == "catchup":
        from app.services.evaluation_alerts import retry_audience
        return await retry_audience(db, job, ids)
    if module == "evaluation":
        from datetime import timedelta
        from app.models.evaluation_content import EvaluationPeriod, EvaluationPeriodStatus
        from app.models.evaluation_process import (Evaluation, EvaluationAssignment,
            EvaluationAssignmentStatus, EvaluationStatus)
        if kind == "reminder":
            employees = select(EvaluationAssignment.evaluator_employee_id).join(
                EvaluationPeriod, EvaluationPeriod.id == EvaluationAssignment.period_id).where(
                    EvaluationAssignment.status == EvaluationAssignmentStatus.pending,
                    EvaluationPeriod.status == EvaluationPeriodStatus.active,
                    EvaluationPeriod.is_disabled.is_(False), EvaluationPeriod.incomplete_closed.is_(False),
                    EvaluationPeriod.end_date > now, EvaluationPeriod.end_date <= now + timedelta(days=3))
            stmt = select(User.id).where(User.id.in_(ids), User.employee_id.in_(employees))
        elif kind == "result" and object_id.isdigit():
            employees = select(EvaluationAssignment.target_employee_id).join(
                Evaluation, Evaluation.assignment_id == EvaluationAssignment.id).join(
                EvaluationPeriod, EvaluationPeriod.id == EvaluationAssignment.period_id).where(
                    Evaluation.id == int(object_id), Evaluation.status == EvaluationStatus.submitted,
                    EvaluationPeriod.is_disabled.is_(False))
            stmt = select(User.id).where(User.id.in_(ids), User.employee_id.in_(employees))
        else:
            return set()
        return set((await db.execute(stmt)).scalars().all())
    if module == "birthday" and object_id.isdigit():
        return await _employee_users(db, ids, [int(object_id)])
    return ids
