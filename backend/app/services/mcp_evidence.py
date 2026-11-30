"""Operational evidence for the portal superuser. All queries use ORM metadata."""
import re
from datetime import datetime, timezone
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Boolean, DateTime, Enum, Integer, String, func, select, text

from app.db.session import Base
from app.models.backup_v4 import BackupRun
from app.models.office_automation import OaLetterAccess
from app.models.user import User
from app.models.notice_read import NoticeRead
from app.models.employee import Employee
from app.models.error_log import ErrorLog
from app.models.loan import LoanRequest
from app.models.push_dispatch import PushDispatchJob, PushDispatchDelivery
from app.services.push_dispatch import dispatch_origin
from app.core import loan_rules

# Only reviewed operational datasets offer row access. Other mapped tables
# support a total count, including tables whose primary key is a credential.
LETTER_TABLES = {"oa_letters", "oa_tasks", "oa_approval_steps", "oa_recipients"}
ROW_TABLES = LETTER_TABLES | {BackupRun.__tablename__} | set("""
sites departments employees users roles permissions role_permissions user_roles user_permissions
push_dispatch_jobs push_dispatch_deliveries push_subscriptions mobile_devices android_notification_inbox
notice_reads notices notice_targets notice_archives notice_attachments user_sessions
loan_requests loan_request_events loan_installments loan_request_guarantors loan_site_settings loan_types
advance_requests advance_request_events advance_settings advance_group_members
leave_request_types leave_request_approvers leave_request_reassignments leave_request_hr_officers
leave_request_mappings sync_logs error_logs error_log_occurrences
insurance_registrations insurance_members insurance_site_settings family_profiles family_change_logs
employee_bank_accounts employee_bank_account_history evaluations evaluation_assignments evaluation_forms
evaluation_periods evaluation_categories profile_photo_requests payroll_receipts attendance_card_receipts
bank_definitions career_page_settings family_members family_documents family_site_settings insurance_documents
insurance_registration_grants evaluation_managers evaluation_manager_assignments evaluation_shift_leads
evaluation_shift_assignments evaluation_exemptions evaluation_department_supervisors evaluation_answers
evaluation_questions evaluation_question_options advance_tiers loan_policies loan_service_overrides
employee_mappings attendance_mappings bank_definitions employee_bank_terms vehicles mobile_app_exemptions
mobile_app_releases geofence_events birthday_reactions usage_stats gps_activity_logs termination_reason_categories
termination_reason_aliases server_stats site_transfers career_applications feedback_messages feedback_replies presence_sessions
""".split())

NAMES = set("""
id site_id user_id employee_id department_id notice_id request_id job_id subscription_id session_id
device_id error_id last_user_id status state kind category attempts count queue_seq out_of_queue
no_device_count target_count loan_type_id policy_id form_id period_id evaluation_id assignment_id
letter_id step_order can_act assigned_employee_id acted_by_user_id assigned_at acted_at task_id action_at
registration_id profile_id role_id permission_id actor_user_id manager_employee_id
native_device_id client_ready is_active is_enabled is_superuser is_published created_at updated_at last_seen first_seen
recorded_at occurred_at resolved_at received_at accepted_at opened_at read_at next_attempt_at
deadline_at finished_at started_at paid_at approved_at published_at revoked_at last_seen_at
expires_at last_synced_at submitted_at action event_type provider transport
""".split())
EXTRA = {"employees": {"first_name", "last_name", "personnel_code"},
         "departments": {"name"}, "sites": {"name"}, "permissions": {"code"}, "roles": {"name"}}


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Catalog(Input):
    dataset: str | None = Field(None, max_length=80)


class Records(Input):
    dataset: str = Field(max_length=80)
    equals: dict[str, str | int | bool | None] = Field(default_factory=dict, max_length=8)
    order_by: str | None = Field(None, max_length=64)
    ascending: bool = False
    time_field: str | None = Field(None, max_length=64)
    start: str | None = Field(None, max_length=40)
    end: str | None = Field(None, max_length=40)
    mode: Literal["rows", "count"] = "rows"
    group_by: str | None = Field(None, max_length=64)
    limit: int = Field(20, ge=1, le=50)
    offset: int = Field(0, ge=0, le=10000)


class Queue(Input):
    site_id: int = Field(gt=0)
    limit: int = Field(5, ge=1, le=30)


class Frames(Input):
    error_group_id: int = Field(gt=0)


def require_admin(viewer):
    if not viewer.is_superuser:
        raise HTTPException(403)


def columns(table):
    if table.name not in ROW_TABLES:
        return {}
    names = NAMES | EXTRA.get(table.name, set())
    return {c.name: c for c in table.c if c.name in names
            and isinstance(c.type, (Boolean, DateTime, Integer, String))
            and (c.name != "session_id" or isinstance(c.type, Integer))}


def table_for(name):
    return Base.metadata.tables.get(name)


async def catalog(db, viewer, args):
    require_admin(viewer)
    if args.dataset is None:
        return {"row_datasets": sorted(name for name in Base.metadata.tables if name in ROW_TABLES),
                "count_only": sorted(set(Base.metadata.tables) - ROW_TABLES)}
    table = table_for(args.dataset)
    if table is None:
        return {"error": "unknown_dataset"}
    fields = columns(table)
    return {"dataset": table.name, "fields": {k: str(c.type) for k, c in fields.items()},
            "relations": {k: sorted(f.target_fullname for f in c.foreign_keys)
                          for k, c in fields.items() if c.foreign_keys}}


def parsed_value(col, value):
    if value is None:
        return None
    if isinstance(col.type, DateTime):
        if not isinstance(value, str):
            raise ValueError()
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            raise ValueError()
        return moment
    if isinstance(col.type, Enum):
        if value not in col.type.enums:
            raise ValueError()
    elif isinstance(col.type, Boolean):
        if type(value) is not bool:
            raise ValueError()
    elif isinstance(col.type, Integer):
        if type(value) is not int or not -(2**31) <= value < 2**31:
            raise ValueError()
    elif type(value) is not str or len(value) > 200:
        raise ValueError()
    return value


async def records(db, viewer, args):
    require_admin(viewer)
    table = table_for(args.dataset)
    if table is None:
        return {"error": "unknown_dataset"}
    fields = columns(table)
    where = []
    try:
        for name, value in args.equals.items():
            col = fields[name]
            where.append(col == parsed_value(col, value))
        if args.time_field or args.start or args.end:
            clock = fields[args.time_field]
            if not isinstance(clock.type, DateTime) or not (args.start or args.end):
                raise ValueError()
            if args.start:
                where.append(clock >= parsed_value(clock, args.start))
            if args.end:
                where.append(clock < parsed_value(clock, args.end))
        if args.dataset in LETTER_TABLES:
            access = select(OaLetterAccess.letter_id).where(OaLetterAccess.employee_id == viewer.employee_id,
                                                          OaLetterAccess.revoked_at.is_(None))
            letter_id = table.c.id if args.dataset == "oa_letters" else table.c.letter_id
            where.append(letter_id.in_(access))
        if args.dataset == "push_dispatch_jobs":
            where.append(table.c.origin == dispatch_origin())
        if args.dataset == "push_dispatch_deliveries":
            where.append(table.c.job_id.in_(select(PushDispatchJob.id).where(PushDispatchJob.origin == dispatch_origin())))
        if args.mode == "count":
            if args.order_by:
                raise ValueError()
            stmt = select(func.count().label("count")).select_from(table)
            if args.group_by:
                group = fields[args.group_by]
                stmt = stmt.add_columns(group).group_by(group).order_by(func.count().desc(), group)
        else:
            if not fields or args.group_by:
                raise ValueError()
            keys = list(table.primary_key.columns)
            if not keys or any(k.name not in fields for k in keys):
                raise ValueError()
            ordering = fields[args.order_by] if args.order_by else keys[0]
            stmt = select(*fields.values()).order_by(
                (ordering.asc() if args.ascending else ordering.desc()).nulls_last(), *keys)
    except (KeyError, ValueError, TypeError):
        return {"error": "invalid_field_value_or_mode", "hint": "inspect evidence_catalog for this dataset"}
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(text("SET LOCAL statement_timeout = '4s'"))
    result = await db.execute(stmt.where(*where).offset(args.offset).limit(args.limit + 1))
    rows = result.mappings().all()
    return {"dataset": table.name, "scope": "letters_with_active_access" if args.dataset in LETTER_TABLES else "portal_database", "observed_at": datetime.now(timezone.utc),
            "rows": [dict(r) for r in rows[:args.limit]],
            "next_offset": args.offset + args.limit if len(rows) > args.limit else None}


async def loan_queue(db, viewer, args):
    require_admin(viewer)
    req = LoanRequest
    result = await db.execute(select(req.id.label("request_id"), req.queue_seq, req.employee_id,
        Employee.personnel_code, Employee.first_name, Employee.last_name)
        .join(Employee, Employee.id == req.employee_id).where(req.site_id == args.site_id,
        req.status == loan_rules.STATUS_WAITING_FINANCE, req.out_of_queue.is_(False))
        .order_by(req.queue_seq.asc().nulls_last(), req.id).limit(args.limit))
    return {"site_id": args.site_id, "observed_at": datetime.now(timezone.utc),
            "waiting_finance": [dict(r, position=i) for i, r in enumerate(result.mappings(), 1)]}


async def error_frames(db, viewer, args):
    require_admin(viewer)
    group = await db.get(ErrorLog, args.error_group_id)
    if group is None:
        return {"found": False}
    frames = re.findall(r'File "(?:[^"\n]*/)?(app/[\w/]+\.py)", line (\d+), in ([\w<>]+)', (group.detail or "")[-65536:])
    return {"group_id": group.id, "last_seen": group.last_seen, "source": "latest_stored_traceback",
            "frames": [{"file": p, "line": int(n), "function": f} for p, n, f in frames[-18:]]}


class NoticeCase(Input):
    site_id: int = Field(gt=0)
    personnel_code: str = Field(min_length=1, max_length=64)
    notice_id: int = Field(gt=0)


async def notice_case(db, viewer, args):
    """Connect a personnel record, a dispatch attempt, its receipt and the independent notice read."""
    require_admin(viewer)
    accounts = (await db.execute(select(Employee.id.label("employee_id"), User.id.label("user_id"),
        Employee.is_active, Employee.is_enabled, User.is_active.label("account_active"))
        .outerjoin(User, User.employee_id == Employee.id).where(Employee.site_id == args.site_id,
        Employee.personnel_code == args.personnel_code).limit(3))).mappings().all()
    result = {"site_id": args.site_id, "notice_id": args.notice_id, "observed_at": datetime.now(timezone.utc),
              "accounts": [dict(row) for row in accounts]}
    if len(accounts) != 1 or accounts[0]["user_id"] is None:
        return result
    user_id = accounts[0]["user_id"]
    job, delivery = PushDispatchJob, PushDispatchDelivery
    bounds = (job.origin == dispatch_origin(), job.notice_id == args.notice_id)
    jobs = await db.execute(select(job.id, job.status, job.created_at, job.no_device_count)
                            .where(*bounds).order_by(job.id.desc()).limit(21))
    deliveries = await db.execute(select(delivery.id, delivery.job_id, delivery.subscription_id,
        delivery.session_id, delivery.status, delivery.attempts, delivery.accepted_at,
        delivery.received_at, delivery.opened_at).join(job, job.id == delivery.job_id)
        .where(*bounds, delivery.user_id == user_id).order_by(delivery.id.desc()).limit(51))
    jobs, deliveries = jobs.mappings().all(), deliveries.mappings().all()
    result.update(notice_jobs=[dict(row) for row in jobs[:20]], more_jobs=len(jobs) > 20,
                  employee_deliveries=[dict(row) for row in deliveries[:50]], more_deliveries=len(deliveries) > 50,
                  notice_read_at=await db.scalar(select(NoticeRead.read_at).where(
                      NoticeRead.user_id == user_id, NoticeRead.notice_id == args.notice_id)))
    return result


TOOLS = {
    "evidence_catalog": (Catalog, catalog, "داده‌های قابل بررسی را پیدا کن. با dataset ستون‌ها و رابطه‌های مدل را ببین."),
    "evidence_query": (Records, records, "ردیف یا شمارش رکورد واقعی با فیلتر برابری، ترتیب، گروه و بازه زمانی ISO دارای منطقه زمانی. پایان بازه انحصاری است. نتیجه صفحه‌بندی می‌شود."),
    "notice_delivery_case": (NoticeCase, notice_case, "پیگیری اطلاعیه برای کد پرسنلی در سایت. کارهای ارسال مربوط به کل اطلاعیه‌اند؛ تحویل‌ها و زمان مشاهده مربوط به همان کارمند. نبود تحویل به تنهایی علت را ثابت نمی‌کند."),
    "loan_payment_queue": (Queue, loan_queue, "نوبت واقعی پرداخت وام در سایت، به ترتیب صف مالی پرتال همراه با نام و کد پرسنلی."),
    "error_stack_frames": (Frames, error_frames, "فایل، تابع و شماره خط‌های برنامه در آخرین traceback ثبت‌شده برای گروه خطا."),
}


class RouteLookup(Input):
    path_fragment: str = Field(min_length=2, max_length=120)
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] | None = None
    offset: int = Field(0, ge=0, le=2000)


async def route_lookup(db, viewer, args):
    """Locate a registered API handler by its route template without executing it."""
    import inspect
    from fastapi.routing import APIRoute
    from app.main import app

    require_admin(viewer)
    matches = []
    for route in app.routes:
        if not isinstance(route, APIRoute) or args.path_fragment not in route.path:
            continue
        if args.method and args.method not in route.methods:
            continue
        endpoint = inspect.unwrap(route.endpoint)
        code = getattr(endpoint, "__code__", None)
        matches.append({"path": route.path, "methods": sorted(route.methods),
                        "module": endpoint.__module__, "function": endpoint.__name__,
                        "line": code.co_firstlineno if code else None})
    return {"matches": matches[args.offset:args.offset + 30], "total": len(matches)}


TOOLS["route_lookup"] = (RouteLookup, route_lookup, "از روی بخشی از مسیر API یا ماژول، مسیر ثبت‌شده، روش، فایل پایتون و تابع مسئول را پیدا کن.")
