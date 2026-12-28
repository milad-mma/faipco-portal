"""
Endpoint های مدیریتی «درخواست مرخصی/ماموریت» (پیشوند /leave-requests-admin).

    - تنظیمات ادمین سایت (نگاشت کاراوب، نوع‌ها، فهرست‌های مرجع، تأییدکننده واحد، مسئول نیروی
      انسانی، وضعیت ماژول): مجوز leave_requests.settings یا sites.manage روی همان سایت
    - گزارش همه درخواست‌های یک سایت و خروجی Excel: leave_requests.view یا leave_requests.manage،
      یا مجوز به‌تفکیک نوع (leave_requests.view.type.<عنوان>) با محدودیت‌های خاص
    - ویرایش/حذف مدیریتی یک درخواست: فقط leave_requests.manage
خطاهای منطقی سرویس‌ها به 400 و نبود مجوز به 403 تبدیل می‌شوند.
"""
import asyncio
import logging
from datetime import date

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.site_settings_revision import check_revision, snapshot
from app.core.deps import get_current_user
from app.core.text_normalize import normalize_search_text
from app.core.site_access import get_sites_with_permission, get_sites_with_permission_prefix
from app.core.site_permission_deps import require_site_permission
from app.db.session import get_db
from app.models.employee import Department, Employee
from app.models.leave_request import LeaveRequestType
from app.models.site import Site
from app.models.user import User
from app.schemas.leave_request import (
    ActionLookupItemOut,
    AdminUpdateRequestIn,
    CardLookupItemOut,
    LeaveRequestApproverOut,
    LeaveRequestHrOfficerOut,
    LeaveRequestMappingIn,
    LeaveRequestMappingOut,
    LeaveRequestModuleStatusOut,
    LeaveRequestOut,
    LeaveRequestTypeIn,
    LeaveRequestTypeOut,
    LeaveRequestTypeUpdateIn,
    OperationLookupItemOut,
    SetApproverIn,
    SetHrOfficerIn,
    SetModuleDisabledIn,
    SetPunchToleranceIn,
)
from app.services import notification_templates
from app.services.kara_schema import ATTENDANCE_SCHEMA_DEFAULTS, LEAVE_SCHEMA_DEFAULTS
from app.services.leave_request_service import LeaveRequestError, LeaveRequestService
from app.services.leave_request_xlsx import build_leave_requests_xlsx
from app.services.leave_request_structure_service import (
    LeaveRequestStructureError,
    LeaveRequestStructureService,
    permission_code_for_type_title,
)

router = APIRouter()
logger = logging.getLogger(__name__)

SITES_MANAGE = "sites.manage"
LEAVE_SETTINGS = "leave_requests.settings"  # Migration 148: تنظیمات مرخصی/ماموریت به تفکیک سایت (بدون مدیریت سایت)


async def _require_settings(db: AsyncSession, user: User, site_id: int | None) -> None:
    """
    تنظیمات مرخصی/ماموریت یک سایت: مجوز leave_requests.settings همان سایت، یا sites.manage همان سایت (مثل قبل).
    """
    if user.is_superuser:
        return
    for code in (LEAVE_SETTINGS, SITES_MANAGE):
        sites = await get_sites_with_permission(db, user, code)
        if sites is None or (site_id is not None and site_id in sites):
            return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="اجازه‌ی تنظیمات مرخصی/ماموریت این سایت را ندارید")


@router.get("/sites/{site_id}/mapping", response_model=LeaveRequestMappingOut | None)
async def get_mapping(
    site_id: int,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """نگاشت کاراوب یک سایت (null اگر تنظیم نشده). مجوز: sites.manage."""
    await _require_settings(db, current_user, site_id)
    return snapshot(response, site_id, "leave-mapping", await LeaveRequestStructureService(db).get_mapping(site_id))


@router.get("/kara-schema-defaults")
async def get_kara_schema_defaults(current_user: User = Depends(get_current_user)):
    """
    نام‌های پیش‌فرض جدول/ستون‌های کاراوب برای تردد و مرخصی/ماموریت.
    فقط برای دکمه «پر کردن با نام‌های کاراوب» در فرم نگاشت؛ هر کاربر واردشده می‌تواند بخواند.
    """
    return {"attendance": ATTENDANCE_SCHEMA_DEFAULTS, "leave": LEAVE_SCHEMA_DEFAULTS}


@router.put("/sites/{site_id}/mapping", response_model=LeaveRequestMappingOut)
async def upsert_mapping(
    site_id: int,
    response: Response,
    payload: LeaveRequestMappingIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    x_settings_revision: str | None = Header(default=None),
):
    """ساخت یا به‌روزرسانی نگاشت کاراوب سایت (اولین ساخت، نوع‌های پیش‌فرض را هم می‌سازد). مجوز: sites.manage."""
    await _require_settings(db, current_user, site_id)
    await check_revision(db, site_id, "leave-mapping", x_settings_revision)
    # نگاشت موجود: فقط فیلدهای ارسال‌شده تغییر می‌کنند (فیلدی که در فرم نیست به پیش‌فرض برنمی‌گردد؛ مثلاً جدول کارت‌ها
    # که پیش‌فرض اسکیما «Cards» است و نام واقعی آن در کاراوب WF_Cards). نگاشت تازه: همه‌ی فیلدها با پیش‌فرض‌ها
    service = LeaveRequestStructureService(db)
    existing = await service.get_mapping(site_id)
    data = payload.model_dump(exclude_unset=True) if existing is not None else payload.model_dump()
    return snapshot(response, site_id, "leave-mapping", await service.upsert_mapping(site_id, data))


@router.delete("/sites/{site_id}/mapping", status_code=status.HTTP_204_NO_CONTENT)
async def delete_mapping(
    site_id: int,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    x_settings_revision: str | None = Header(default=None),
):
    """حذف نگاشت سایت (ماژول برای سایت غیرفعال می‌شود). مجوز: sites.manage."""
    await _require_settings(db, current_user, site_id)
    await check_revision(db, site_id, "leave-mapping", x_settings_revision)
    await LeaveRequestStructureService(db).delete_mapping(site_id)
    snapshot(response, site_id, "leave-mapping", None)


@router.get("/sites/{site_id}/action-lookup", response_model=list[ActionLookupItemOut])
async def get_action_lookup(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    فهرست WF_Action کاراوب (ActionId + عنوان فارسی) برای فهرست کمکی فرم «افزودن نوع درخواست».
    مجوز: sites.manage. 400 اگر نگاشت یا اتصال کاراوب سایت مشکل داشته باشد.
    """
    await _require_settings(db, current_user, site_id)
    try:
        return await LeaveRequestService(db).list_action_lookup(site_id)
    except LeaveRequestError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/sites/{site_id}/operation-lookup", response_model=list[OperationLookupItemOut])
async def get_operation_lookup(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """فهرست WF_OperationTypes کاراوب (OperationId + عنوان) برای فرم «افزودن نوع درخواست». مجوز: sites.manage."""
    await _require_settings(db, current_user, site_id)
    try:
        return await LeaveRequestService(db).list_operation_lookup(site_id)
    except LeaveRequestError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/sites/{site_id}/card-lookup", response_model=list[CardLookupItemOut])
async def get_card_lookup(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """فهرست کارت‌های کاراوب (Card_No + عنوان + ActionId کارت) برای فرم «افزودن نوع درخواست». مجوز: sites.manage."""
    await _require_settings(db, current_user, site_id)
    try:
        return await LeaveRequestService(db).list_card_lookup(site_id)
    except LeaveRequestError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/sites/{site_id}/types", response_model=list[LeaveRequestTypeOut])
async def list_types(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    همه نوع‌های درخواست یک سایت (فعال و غیرفعال).
    مجوز: sites.manage یا leave_requests.manage (منابع انسانی برای فیلتر/ویرایش نوع در صفحه گزارش به آن نیاز دارد).
    """
    # دارنده leave_requests.manage روی این سایت (یا سراسری) بدون sites.manage هم می‌تواند بخواند
    if not current_user.is_superuser:
        manage_sites = await get_sites_with_permission(db, current_user, "leave_requests.manage")
        has_leave_manage = manage_sites is None or site_id in manage_sites  # None = مجوز سراسری
        if not has_leave_manage:
            await _require_settings(db, current_user, site_id)
    return await LeaveRequestStructureService(db).list_types(site_id)


@router.post("/sites/{site_id}/types", response_model=LeaveRequestTypeOut)
async def add_type(
    site_id: int,
    payload: LeaveRequestTypeIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """ساخت یک نوع درخواست جدید برای سایت (مجوز مشاهده‌ی عنوانش هم ساخته می‌شود). مجوز: sites.manage."""
    await _require_settings(db, current_user, site_id)
    return await LeaveRequestStructureService(db).add_type(
        site_id, payload.title, payload.is_mission, payload.is_hourly, payload.action_id, payload.operation_id, payload.card_no,
        payload.is_forgotten_punch, payload.is_exit_permit,
        max_past_days=payload.max_past_days, max_future_days=payload.max_future_days,
    )


@router.put("/types/{type_id}", response_model=LeaveRequestTypeOut)
async def update_type(
    type_id: int,
    payload: LeaveRequestTypeUpdateIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """ویرایش جزئی یک نوع درخواست (فقط فیلدهای غیر None). مجوز: sites.manage روی سایتِ نوع. 404 اگر نوع نباشد."""
    # سایت از روی خودِ نوع تعیین می‌شود چون مسیر site_id ندارد
    leave_type = await db.get(LeaveRequestType, type_id)
    if leave_type is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="نوع درخواست موردنظر یافت نشد")
    await _require_settings(db, current_user, leave_type.site_id)
    try:
        data = {k: v for k, v in payload.model_dump().items() if v is not None}  # فیلدهای خالی اعمال نمی‌شوند
        # مهلت ثبت: null فرستاده‌شده یعنی «بدون محدودیت»
        for key in ("max_past_days", "max_future_days"):
            if key in payload.model_fields_set:
                data[key] = getattr(payload, key)
        return await LeaveRequestStructureService(db).update_type(type_id, data)
    except LeaveRequestStructureError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.delete("/types/{type_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_type(
    type_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """حذف یک نوع درخواست (نوع ناموجود بی‌صدا 204 می‌دهد). مجوز: sites.manage روی سایتِ نوع."""
    leave_type = await db.get(LeaveRequestType, type_id)
    if leave_type is None:
        return
    await _require_settings(db, current_user, leave_type.site_id)
    await LeaveRequestStructureService(db).delete_type(type_id)


@router.get("/sites/{site_id}/approvers", response_model=list[LeaveRequestApproverOut])
async def list_approvers(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """تأییدکننده‌های دستی واحدهای یک سایت. مجوز: sites.manage."""
    await _require_settings(db, current_user, site_id)
    return await LeaveRequestStructureService(db).list_approvers(site_id)


@router.put("/departments/{department_id}/approver", response_model=LeaveRequestApproverOut)
async def set_approver(
    department_id: int,
    payload: SetApproverIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    تعیین/جایگزینی تأییدکننده دستی یک واحد. مجوز: sites.manage روی سایتِ واحد، و اگر تأییدکننده از پرسنل
    سایت دیگری است روی سایت او هم. 404 اگر واحد نباشد، 403 سایت غیرمجاز، 400 اگر پرسنل نباشد.
    """
    # سایت از روی واحد تعیین می‌شود چون مسیر site_id ندارد
    department = await db.get(Department, department_id)
    if department is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="واحد سازمانی موردنظر یافت نشد")
    await _require_settings(db, current_user, department.site_id)
    approver = await db.get(Employee, payload.approver_employee_id)
    if approver is not None and approver.site_id != department.site_id:
        await _require_settings(db, current_user, approver.site_id)
    structure = LeaveRequestStructureService(db)
    old_code = await _manual_approver_code(db, department_id)
    try:
        record = await structure.set_approver(department_id, payload.approver_employee_id)
    except LeaveRequestStructureError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    out = LeaveRequestApproverOut.model_validate(record)
    # درخواست‌های بدون تصمیمِ پرسنل این واحد که پیش تأییدکننده‌ی دستی قبلی‌اند به تأییدکننده‌ی امروز منتقل می‌شوند
    if old_code is not None and old_code != _emp_code(record.approver_employee):
        codes = await _department_codes(db, department_id)
        result = await _safe_reassign(
            db,
            department.site_id,
            reason="تغییر تأییدکننده‌ی دستی واحد",
            from_emp_nos={old_code},
            requester_codes=codes,
            by_user_id=current_user.id,
        )
        out.reassigned, out.unresolved_count = result["changed"], len(result["unresolved"])
    return out


@router.delete("/departments/{department_id}/approver", status_code=status.HTTP_204_NO_CONTENT)
async def remove_approver(
    department_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """حذف تأییدکننده دستی یک واحد (واحد ناموجود بی‌صدا 204 می‌دهد). مجوز: sites.manage روی سایتِ واحد."""
    department = await db.get(Department, department_id)
    if department is None:
        return
    await _require_settings(db, current_user, department.site_id)
    await LeaveRequestStructureService(db).remove_approver(department_id)


@router.put("/sites/{site_id}/punch-tolerance", response_model=LeaveRequestModuleStatusOut)
async def set_punch_tolerance(
    site_id: int,
    payload: SetPunchToleranceIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """تلرانس (دقیقه) تطبیق تردد با مرخصی/ماموریت ساعتی این سایت. مجوز: sites.manage."""
    await _require_settings(db, current_user, site_id)
    try:
        return await LeaveRequestStructureService(db).set_punch_tolerance(site_id, payload.minutes)
    except LeaveRequestStructureError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/sites/{site_id}/module-status", response_model=LeaveRequestModuleStatusOut)
async def get_module_status(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """وضعیت ماژول برای سایت: نگاشت دارد؟ از پنل غیرفعال شده؟ مجوز: sites.manage."""
    await _require_settings(db, current_user, site_id)
    return await LeaveRequestStructureService(db).get_module_status(site_id)


@router.put("/sites/{site_id}/module-status", response_model=LeaveRequestModuleStatusOut)
async def set_module_status(
    site_id: int,
    payload: SetModuleDisabledIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """فعال/غیرفعال‌کردن موقت ماژول برای سایت. مجوز: sites.manage. 400 اگر سایت نگاشت نداشته باشد."""
    await _require_settings(db, current_user, site_id)
    try:
        return await LeaveRequestStructureService(db).set_module_disabled(site_id, payload.is_disabled)
    except LeaveRequestStructureError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/sites/{site_id}/hr-officer", response_model=LeaveRequestHrOfficerOut | None)
async def get_hr_officer(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """مسئول نیروی انسانی سایت (تأییدکننده نهایی «تردد فراموش‌شده»)؛ null اگر تعیین نشده. مجوز: sites.manage."""
    await _require_settings(db, current_user, site_id)
    return await LeaveRequestStructureService(db).get_hr_officer(site_id)


@router.put("/sites/{site_id}/hr-officer", response_model=LeaveRequestHrOfficerOut)
async def set_hr_officer(
    site_id: int,
    payload: SetHrOfficerIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """تعیین/جایگزینی مسئول نیروی انسانی سایت. مجوز: sites.manage. 400 اگر پرسنل از این سایت نباشد یا کد پرسنلی عددی نداشته باشد."""
    await _require_settings(db, current_user, site_id)
    structure = LeaveRequestStructureService(db)
    previous = await structure.get_hr_officer(site_id)
    old_code = _emp_code(previous.employee) if previous is not None else None
    try:
        record = await structure.set_hr_officer(site_id, payload.employee_id)
    except LeaveRequestStructureError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    out = LeaveRequestHrOfficerOut.model_validate(record)
    # ترددهای فراموش‌شده‌ای که در مرحله‌ی منابع انسانی پیش مسئول قبلی‌اند به مسئول جدید منتقل می‌شوند
    if old_code is not None and old_code != _emp_code(record.employee):
        result = await _safe_reassign(
            db,
            site_id,
            reason="تغییر مسئول نیروی انسانی",
            from_emp_nos={old_code},
            old_hr_emp_no=old_code,
            hr_only=True,
            by_user_id=current_user.id,
        )
        out.reassigned, out.unresolved_count = result["changed"], len(result["unresolved"])
    return out


def _emp_code(employee: Employee | None) -> int | None:
    code = str(getattr(employee, "personnel_code", "") or "")
    return int(code) if code.isdigit() else None


async def _manual_approver_code(db: AsyncSession, department_id: int) -> int | None:
    from app.models.leave_request import LeaveRequestApprover

    approver_id = (
        await db.execute(
            select(LeaveRequestApprover.approver_employee_id).where(LeaveRequestApprover.department_id == department_id)
        )
    ).scalar_one_or_none()
    return _emp_code(await db.get(Employee, approver_id)) if approver_id is not None else None


async def _department_codes(db: AsyncSession, department_id: int) -> set[int]:
    codes = (await db.execute(select(Employee.personnel_code).where(Employee.department_id == department_id))).scalars()
    return {int(c) for c in codes if c and str(c).isdigit()}


async def _safe_reassign(db: AsyncSession, site_id: int, **kwargs) -> dict:
    """انتقال تأییدکننده بعد از ذخیره‌ی تنظیمات؛ خطای کاراوب ذخیره‌ی تنظیمات را خراب نمی‌کند (فقط لاگ)."""
    try:
        result = await LeaveRequestService(db).reassign_approvers(site_id, **kwargs)
        await db.commit()
        return result
    except Exception:
        await db.rollback()
        logger.exception("انتقال درخواست‌های مرخصی/ماموریت بعد از تغییر تنظیمات سایت %s ناموفق بود", site_id)
        return {"changed": 0, "unresolved": []}


# ---------- درخواست‌های مانده پیش تأییدکننده‌ی ترک‌کار ----------


@router.get("/sites/{site_id}/stuck-approvers", response_model=list[LeaveRequestOut])
async def list_stuck_requests(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """درخواست‌های بدون تصمیمی که پیش تأییدکننده‌ی ترک‌کار مانده‌اند. مجوز: sites.manage."""
    await _require_settings(db, current_user, site_id)
    try:
        return await LeaveRequestService(db).stuck_requests(site_id)
    except LeaveRequestError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/sites/{site_id}/reassign-approvers")
async def reassign_stuck_requests(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    «انتقال به تأییدکننده‌های فعلی»: درخواست‌های مانده پیش تأییدکننده‌ی ترک‌کار به سرپرست امروز (زنجیره‌ی کاراوب /
    تأییدکننده‌ی دستی) یا مسئول نیروی انسانی فعلی منتقل می‌شوند. مجوز: sites.manage.
    """
    await _require_settings(db, current_user, site_id)
    try:
        result = await LeaveRequestService(db).reassign_approvers(
            site_id, reason="انتقال دستی از پنل تنظیمات", by_user_id=current_user.id
        )
    except LeaveRequestError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    await db.commit()
    return {"reassigned": result["changed"], "unresolved": len(result["unresolved"])}


@router.delete("/sites/{site_id}/hr-officer", status_code=status.HTTP_204_NO_CONTENT)
async def remove_hr_officer(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """حذف مسئول نیروی انسانی سایت. مجوز: sites.manage."""
    await _require_settings(db, current_user, site_id)
    await LeaveRequestStructureService(db).remove_hr_officer(site_id)


# ---------- مشاهده/ویرایش مدیریتی (حراست/منابع انسانی) ----------


async def _get_view_access(db: AsyncSession, user: User, site_id: int) -> list | None:
    """
    سطح دسترسی کاربر به گزارش درخواست‌های یک سایت را تعیین می‌کند.
    خروجی: None = دسترسی کامل (superuser یا leave_requests.view/manage روی سایت)؛
    لیست شناسه نوع = فقط همین نوع‌ها (مجوزهای leave_requests.view.type.<عنوان>)؛ بدون هیچ دسترسی، 403.
    """
    if user.is_superuser:
        return None
    # مجوز کامل مشاهده یا مدیریت روی این سایت (None = مجوز سراسری روی همه سایت‌ها)
    view_sites = await get_sites_with_permission(db, user, "leave_requests.view")
    manage_sites = await get_sites_with_permission(db, user, "leave_requests.manage")
    has_view = view_sites is None or site_id in view_sites
    has_manage = manage_sites is None or site_id in manage_sites
    if has_view or has_manage:
        return None

    # مجوزهای به‌تفکیک نوع که برای این سایت معتبرند
    type_permission_map = await get_sites_with_permission_prefix(db, user, "leave_requests.view.type.")
    allowed_codes = {code for code, sites in type_permission_map.items() if sites is None or site_id in sites}
    if not allowed_codes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="دسترسی لازم برای مشاهده درخواست‌های این سایت را ندارید",
        )

    # تبدیل کد مجوز (بر اساس عنوان) به شناسه نوع‌های همین سایت
    site_types = await db.execute(select(LeaveRequestType).where(LeaveRequestType.site_id == site_id))
    allowed_type_ids = [t.id for t in site_types.scalars().all() if permission_code_for_type_title(t.title) in allowed_codes]
    if allowed_type_ids:
        return allowed_type_ids

    # مجوز نوع دارد ولی هیچ نوعی با آن عنوان در این سایت نیست
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="دسترسی لازم برای مشاهده درخواست‌های این سایت را ندارید",
    )


async def _has_global_leave_access(db: AsyncSession, user: User) -> bool:
    """
    مجوز سراسری (همه‌ی سایت‌ها) برای مشاهده/مدیریت درخواست‌ها؟ فقط چنین کاربری درخواست‌های کد پرسنلی‌ای را که در
    هیچ سایت پرتال نیست (مثلاً Sync نشده) می‌بیند؛ مسئول یک سایت فقط پرسنل همان سایت را.
    """
    if user.is_superuser:
        return True
    return (
        await get_sites_with_permission(db, user, "leave_requests.manage") is None
        or await get_sites_with_permission(db, user, "leave_requests.view") is None
    )


@router.get("/sites/{site_id}/all", response_model=list[LeaveRequestOut])
async def list_all_for_site(
    site_id: int,
    date_from: date | None = None,
    date_to: date | None = None,
    status_filter: str | None = None,
    type_id: int | None = None,
    department: str | None = None,
    search: str | None = Query(default=None, max_length=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    گزارش همه درخواست‌های یک سایت با فیلترهای اختیاری (بازه تاریخ، وضعیت، نوع، واحد، جست‌وجوی متنی
    روی نام درخواست‌دهنده / کد پرسنلی / نوع / توضیح).
    مجوز: leave_requests.view/manage یا مجوز به‌تفکیک نوع (با محدودیت‌های زیر)؛ وگرنه 403.
    خطاها: 400 برای خطای منطقی سرویس، 500 با متن خطا برای مشکل دیتابیس کاراوب.
    """
    allowed_type_ids = await _get_view_access(db, current_user, site_id)
    # نقش محدود به نوع (مثل «حراست»): فیلتر بازه تاریخ نادیده گرفته می‌شود (بدون خطا)
    is_type_restricted = allowed_type_ids is not None
    if is_type_restricted:
        date_from = None
        date_to = None
    try:
        items = await LeaveRequestService(db).list_all_for_site(
            site_id, allowed_type_ids, date_from, date_to, status_filter, type_id, department,
            include_unknown=await _has_global_leave_access(db, current_user),
        )
    except LeaveRequestError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:  # noqa: BLE001
        # خطای دیتابیس کاراوب (ستون/جدول نگاشت‌شده ناموجود، قطع اتصال و ...): چون این صفحه
        # فقط برای ادمین/منابع انسانی است، متن خطا برای عیب‌یابی در پاسخ برگردانده می‌شود
        logger.exception("دریافت فهرست درخواست‌های مرخصی/ماموریت سایت %s با خطا مواجه شد", site_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"خطا در خواندن درخواست‌ها از کاراوب: {str(e)[:400]}",
        )
    if is_type_restricted:
        # نقش محدود به نوع، درخواست‌های «در حال بررسی» انواع ساعتی را نمی‌بیند (روزانه اشکالی ندارد).
        # ملاک ساعتی‌بودن، پربودن start_hour است که برای انواع روزانه در WF_Requests خالی است.
        items = [
            item
            for item in items
            if not (item["status"] == "pending" and item["start_hour"] is not None)
        ]
    key = normalize_search_text(search or "").strip()
    if key:
        items = [
            item
            for item in items
            if key
            in normalize_search_text(
                " ".join(
                    str(item.get(f) or "") for f in ("requester_name", "emp_no", "type_title", "description")
                )
            )
        ]
    return items


@router.get("/sites/{site_id}/export")
async def export_leave_requests(
    site_id: int,
    date_from: date | None = None,
    date_to: date | None = None,
    status_filter: str | None = None,
    type_id: int | None = None,
    department: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    خروجی Excel گزارش درخواست‌های سایت با همان فیلترهای list_all_for_site (آنچه کاربر می‌بیند، همان را می‌گیرد).
    مجوز: فقط دسترسی کامل (leave_requests.view/manage)؛ نقش محدود به نوع 403 می‌گیرد.
    """
    allowed_type_ids = await _get_view_access(db, current_user, site_id)
    # نقش محدود به نوع حق خروجی Excel ندارد؛ این بررسی سمت سرور جلوی فراخوانی مستقیم را می‌گیرد
    if allowed_type_ids is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="شما مجاز به تهیه خروجی Excel نیستید"
        )
    try:
        items = await LeaveRequestService(db).list_all_for_site(
            site_id, allowed_type_ids, date_from, date_to, status_filter, type_id, department,
            include_unknown=await _has_global_leave_access(db, current_user),
        )
    except LeaveRequestError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    # ساخت فایل و برگرداندن به‌صورت دانلود
    site = await db.get(Site, site_id)
    content = await asyncio.to_thread(build_leave_requests_xlsx, items, site.name if site else "")  # ساخت Excel حلقه‌ی async را معطل نکند
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="leave-requests-{site_id}.xlsx"'},
    )


@router.delete("/sites/{site_id}/requests/{request_id}", status_code=status.HTTP_204_NO_CONTENT)
async def admin_delete_request(
    site_id: int,
    request_id: int,
    expected_stamp: str | None = Header(None,alias="X-Leave-Stamp"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    حذف درخواست با رسید معتبر و حفظ سوابق دستی.
    مجوز: leave_requests.manage. 400 اگر درخواست پیدا نشود.
    """
    await require_site_permission(db, current_user, site_id, "leave_requests.manage")
    try:
        await LeaveRequestService(db).admin_delete_request(
            site_id, request_id,user=current_user,expected=expected_stamp, include_unknown=await _has_global_leave_access(db, current_user)
        )
    except LeaveRequestError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.put("/sites/{site_id}/requests/{request_id}")
async def admin_update_request(
    site_id: int,
    request_id: int,
    payload: AdminUpdateRequestIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    ویرایش مدیریتی و رفع مغایرت با ثبت دلیل و کنترل رسید کارکرد.
    مجوز: leave_requests.manage. 400 برای خطای منطقی سرویس.
    """
    await require_site_permission(db, current_user, site_id, "leave_requests.manage")
    # exclude_unset فقط فیلدهایی را می‌فرستد که کلاینت واقعاً داده؛ None عمدی معنادار است
    # (is_final_approved=None یعنی برگرداندن به «در حال بررسی») و نباید فیلتر شود
    try:
        await LeaveRequestService(db).admin_update_request(
            site_id, request_id, payload.model_dump(exclude_unset=True),user=current_user,
            include_unknown=await _has_global_leave_access(db, current_user),
        )
    except LeaveRequestError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return {"ok": True}


# ---------- متن اعلان‌ها (قابل‌ویرایش برای هر سایت؛ notification_templates) ----------


class LeaveTemplatesIn(BaseModel):
    texts: dict[str, str | None] = Field(default_factory=dict)


@router.get("/sites/{site_id}/notification-templates")
async def get_leave_notification_templates(
    site_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """متن اعلان‌های مرخصی/ماموریت و تردد فراموش‌شده‌ی این سایت. مجوز: sites.manage (همان تنظیمات مرخصی)."""
    await _require_settings(db, current_user, site_id)
    if await db.get(Site, site_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="سایت پیدا نشد")
    return await notification_templates.list_templates(db, "leave", site_id)


@router.put("/sites/{site_id}/notification-templates")
async def put_leave_notification_templates(
    site_id: int,
    payload: LeaveTemplatesIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """ذخیره‌ی متن اعلان‌ها؛ متن خالی = برگشت به پیش‌فرض."""
    await _require_settings(db, current_user, site_id)
    if await db.get(Site, site_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="سایت پیدا نشد")
    try:
        return await notification_templates.save_templates(db, "leave", site_id, payload.texts)
    except notification_templates.TemplateError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.get("/sites/{site_id}/requests/{request_id}/inspection")
async def inspect_leave_request(site_id:int,request_id:int,db:AsyncSession=Depends(get_db),
                                current_user:User=Depends(get_current_user)):
    from app.services.leave_admin import inspect_request
    await require_site_permission(db,current_user,site_id,"leave_requests.manage")
    try:
        return await inspect_request(LeaveRequestService(db),site_id,request_id)
    except LeaveRequestError as exc:
        raise HTTPException(400,str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503,"بررسی کارکرد ممکن نشد. هیچ تغییری ثبت نشد.") from exc
