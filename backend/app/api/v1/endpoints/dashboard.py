"""
داشبورد مدیریتی — آمار به تفکیک سایت.

GET /dashboard/site-stats: برای هر سایت فعالِ در دسترس کاربر یک ردیف با همان شاخص‌های کارت‌های داشبورد
(پرسنل فعال، واحدها و واحدهای بدون سرپرست، وضعیت همگام‌سازی امروز، اطلاعیه‌های ۷ روز اخیر، پرسنل بدون دسترسی پرتال).
فرانت با همین داده هم کارت‌های «همه‌ی سایت‌ها» را جمع می‌زند و هم با انتخاب یک سایت فقط آن را نشان می‌دهد.

ایزوله‌سازی چندسایتی مثل Endpointهای اصلی هر کارت: پرسنل/واحدها با get_accessible_site_ids، همگام‌سازی فقط برای
سایت‌های دارای sync.view (وگرنه null)، اطلاعیه‌ها فقط با notices.view (وگرنه null).
"""
from __future__ import annotations

from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import func, select, and_, or_, distinct
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_superuser
from app.core.site_access import get_accessible_site_ids, get_sites_with_permission
from app.db.session import get_db
from app.models.employee import Department, Employee
from app.models.site import Site
from app.models.sync_log import SyncLog, SyncRunStatus
from app.models.user import User
from app.models.notice import Notice, NoticeStatus, NoticeTarget as Target, NoticeTargetType as Kind
from app.models.presence_session import PresenceSession as Session
from app.models.error_log import ErrorLog
from app.models.backup_settings import BackupSettings

TEHRAN = ZoneInfo("Asia/Tehran")

router = APIRouter()


class SiteStatsOut(BaseModel):
    """آمار یک سایت برای کارت‌های داشبورد. مقدار null = کاربر برای این سایت مجوز آن شاخص را ندارد."""

    site_id: int
    site_name: str
    employees_active: int
    departments_total: int
    departments_without_supervisor: int
    sync_today: str | None  # success / failed / partial / running / not_run / null (بدون مجوز sync.view)
    notices_week: int | None  # اطلاعیه‌های منتشرشده‌ی ۷ روز اخیر که به این سایت می‌رسند؛ null = بدون notices.view
    portal_disabled: int
    notices_unique: int | None = None


@router.get("/site-stats", response_model=list[SiteStatsOut])
async def site_stats(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """آمار کارت‌های داشبورد به تفکیک سایت‌های فعالِ در دسترس کاربر (مرتب بر اساس نام). دسترسی: هر کاربر واردشده."""
    accessible = await get_accessible_site_ids(db, current_user)  # None = همه
    sites_stmt = select(Site.id, Site.name).where(Site.is_active.is_(True)).order_by(Site.name)
    if accessible is not None:
        sites_stmt = sites_stmt.where(Site.id.in_(accessible))
    sites = (await db.execute(sites_stmt)).all()
    if not sites:
        return []
    site_ids = [sid for sid, _ in sites]

    # پرسنل فعال و پرسنل بدون دسترسی پرتال، در یک کوئری
    emp_rows = (
        await db.execute(
            select(
                Employee.site_id,
                func.count(),
                func.count().filter(Employee.is_enabled.is_(False)),
            )
            .where(Employee.is_active.is_(True), Employee.site_id.in_(site_ids))
            .group_by(Employee.site_id)
        )
    ).all()
    employees = {sid: (int(total), int(disabled)) for sid, total, disabled in emp_rows}

    dept_rows = (
        await db.execute(
            select(
                Department.site_id,
                func.count(),
                func.count().filter(Department.supervisor_user_id.is_(None)),
            )
            .where(Department.site_id.in_(site_ids))
            .group_by(Department.site_id)
        )
    ).all()
    departments = {sid: (int(total), int(no_sup)) for sid, total, no_sup in dept_rows}

    # همگام‌سازی امروز: آخرین اجرای امروزِ هر سایت (از نیمه‌شب تهران)
    sync_sites = await get_sites_with_permission(db, current_user, "sync.view")  # None = همه، set خالی = هیچ
    sync_today: dict[int, str] = {}
    sync_allowed = set(site_ids) if sync_sites is None else sync_sites & set(site_ids)
    if sync_allowed:
        today_start = datetime.now(TEHRAN).replace(hour=0, minute=0, second=0, microsecond=0)
        logs = (
            await db.execute(
                select(SyncLog.site_id, SyncLog.status)
                .where(SyncLog.site_id.in_(sync_allowed), SyncLog.started_at >= today_start)
                .order_by(SyncLog.site_id, SyncLog.started_at.desc())
            )
        ).all()
        latest: dict[int, SyncRunStatus] = {}
        for sid, run_status in logs:
            latest.setdefault(sid, run_status)
        for sid in sync_allowed:
            status = latest.get(sid)
            sync_today[sid] = "not_run" if status is None else status.value  # success / failed / partial / running

    # اطلاعیه‌های هفته‌ی اخیر که به هر سایت می‌رسند (فقط سایت‌های دارای notices.view)
    notice_sites = await get_sites_with_permission(db, current_user, "notices.view")
    notices_allowed = set(site_ids) if notice_sites is None else notice_sites & set(site_ids)
    counts, unique = await notice_counts(db, notices_allowed) if notices_allowed else ({}, None)
    return [
        SiteStatsOut(
            site_id=sid,
            site_name=name,
            employees_active=employees.get(sid, (0, 0))[0],
            departments_total=departments.get(sid, (0, 0))[0],
            departments_without_supervisor=departments.get(sid, (0, 0))[1],
            sync_today=sync_today.get(sid),
            notices_week=counts.get(sid, 0) if sid in notices_allowed else None,
            notices_unique=unique if sid in notices_allowed else None,
            portal_disabled=employees.get(sid, (0, 0))[1],
        )
        for sid, name in sites
    ]


async def notice_counts(db, sites):
    """Deduplicate overlapping targets per site and across all allowed sites."""
    now = datetime.now(timezone.utc)
    pairs = (
        select(Site.id.label("site"), Notice.id.label("notice"))
        .select_from(Notice).join(Target, Target.notice_id == Notice.id)
        .outerjoin(Employee, and_(Target.target_type == Kind.employee, Employee.id == Target.target_id))
        .outerjoin(Department, and_(Target.target_type == Kind.department, Department.id == Target.target_id))
        .join(Site, or_(Target.target_type == Kind.all,
                        and_(Target.target_type == Kind.site, Site.id == Target.target_id),
                        Site.id == Employee.site_id, Site.id == Department.site_id))
        .where(Site.id.in_(sites), Notice.status == NoticeStatus.published,
               Notice.is_deleted.is_(False), Notice.publish_at.between(now - timedelta(days=7), now))
        .distinct().cte("reach")
    )
    total = select(func.count(distinct(pairs.c.notice))).scalar_subquery()
    rows = (await db.execute(select(pairs.c.site, func.count(), total).group_by(pairs.c.site))).all()
    return {sid: n for sid, n, _ in rows}, rows[0][2] if rows else 0


@router.get("/operations")
async def operations(response: Response, db: AsyncSession = Depends(get_db),
                     _admin: User = Depends(require_superuser)):
    """Aggregate only. No account IDs, error messages or backup destinations."""
    from app.services.gps_attendance_service import presence_alive_since

    response.headers["Cache-Control"] = "private, no-store"
    now = datetime.now(TEHRAN)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    seen = func.coalesce(Session.last_seen_at, Session.connected_at)
    alive = and_(Session.disconnected_at.is_(None), seen >= presence_alive_since("portal"))
    counts = (await db.execute(
        select(Employee.site_id, func.count(distinct(Employee.id)),
               func.count(distinct(Employee.id)).filter(alive))
        .select_from(Session).join(Employee, Employee.id == Session.employee_id)
        .join(Site, Site.id == Employee.site_id)
        .where(Session.kind == "app", Session.source == "portal", Session.connected_at <= now,
               or_(func.coalesce(Session.disconnected_at, seen) >= midnight, alive),
               Employee.is_active.is_(True), Site.is_active.is_(True))
        .group_by(Employee.site_id)
    )).all()
    errors = select(func.count()).select_from(ErrorLog).where(
        ErrorLog.resolved_at.is_(None), ErrorLog.last_seen >= midnight,
        ErrorLog.kind == "error").scalar_subquery()
    settings = select(BackupSettings.last_run_at, BackupSettings.last_run_success,
                      BackupSettings.schedule_enabled).limit(1).cte("settings")
    row = (await db.execute(select(errors.label("errors"), *(
        select(c).scalar_subquery().label(c.name) for c in settings.c
    )))).mappings().one()
    return dict(at=now, sites=[dict(site_id=i, today=t, online=o) for i, t, o in counts], **row)
