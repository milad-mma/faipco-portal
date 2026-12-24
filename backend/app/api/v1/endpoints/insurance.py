"""
Endpoint های ماژول «بیمه تکمیلی» (پیشوند /insurance).

پرسنل (هر کاربر واردشده که به پرسنلی متصل است):
  GET    /insurance/me                    وضعیت + داده‌ی فرم (اطلاعات پرسنل، ثبت‌نام قبلی، نرخ‌ها، نکات)
  PUT    /insurance/me                    ثبت / ویرایش ثبت‌نام (جایگزینی کامل اعضا)
  POST   /insurance/me/documents          آپلود مدرک کفالت (قبل از ثبت نهایی)
  DELETE /insurance/me/documents/{id}     حذف مدرک خودم
  GET    /insurance/documents/{id}        دانلود مدرک (صاحب مدرک یا دارنده‌ی insurance.view)

مدیریت (مجوز insurance.view برای مشاهده، insurance.manage برای تغییر):
  GET    /insurance/settings              خواندن تنظیمات ماژول
  PUT    /insurance/settings              فعال/غیرفعال، جدول نرخ، نکات
  GET    /insurance/registrations         فهرست (جستجو/صفحه‌بندی، محدود به سایت‌های مجاز)
  GET    /insurance/registrations/{id}    جزئیات + اعضا + مدارک
  DELETE /insurance/registrations/{id}    حذف ثبت‌نام
  GET    /insurance/export                خروجی Excel (+ مبلغ حق بیمه هر نفر و جمع خانواده)
  POST   /insurance/registrations/{id}/review-left   «بررسی شد» هشدار ترک کار (insurance.view)
  GET    /insurance/grants                ثبت‌نام اختصاصی افراد خاص (insurance.manage)
  POST   /insurance/grants                افزودن بازه‌ی ثبت‌نام اختصاصی برای یک پرسنل
  DELETE /insurance/grants/{id}           حذف/پایان بازه

منطق اصلی در services/insurance_service.py است؛ اینجا فقط احراز هویت، تعیین
سایت‌های مجاز و تبدیل خطاهای سرویس به کد HTTP انجام می‌شود.
"""

from datetime import datetime
from typing import Literal
from sqlalchemy import select, func
from app.services import file_store as fs
from app.services import insurance_periods as periods
from app.schemas.insurance import ContractIn, InsuranceAction, LegacyContractIn

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_permission
from app.core.site_access import get_sites_with_permission
from app.core.site_permission_deps import require_site_permission
from app.db.session import get_db
from app.models.employee import Employee
from app.models.site import Site
from app.models.user import User
from app.schemas.insurance import (
    InsuranceDocumentOut,
    InsuranceGrantIn,
    InsuranceGrantOut,
    InsuranceListOut,
    InsuranceMyStatusOut,
    InsuranceRegistrationIn,
    InsuranceRegistrationOut,
    InsuranceRejectDocumentIn,
    InsuranceRejectDocumentOut,
    InsuranceSettingsIn,
    InsuranceInvoiceGuideOut,
    InsuranceSettingsOut,
    InsuranceSiteStatusIn,
    InsuranceSiteStatusOut,
)
from app.services.insurance_service import InsuranceDisabledError, InsuranceError, InsuranceService

router = APIRouter()


async def _require_employee(db: AsyncSession, current_user: User) -> Employee:
    """
    رکورد پرسنل متصل به کاربر جاری را برمی‌گرداند.
    اگر کاربر به پرسنلی وصل نباشد 400 و اگر رکورد پرسنل پیدا نشود 404 می‌دهد.
    """
    if current_user.employee_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="این قابلیت فقط برای حساب‌های متصل به پرسنل در دسترس است",
        )
    employee = await db.get(Employee, current_user.employee_id)
    if employee is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="پرسنل موردنظر یافت نشد")
    return employee


# ---------- پرسنل ----------


@router.get("/me", response_model=InsuranceMyStatusOut)
async def my_insurance(
    contract_id: int | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """داده‌ی کامل صفحه‌ی بیمه برای کاربر جاری (کاربر بدون پرسنل هم پاسخ می‌گیرد، با employee=null)."""
    employee = await db.get(Employee, current_user.employee_id) if current_user.employee_id else None
    return await InsuranceService(db, contract_id).my_status(employee)


@router.get("/invoice-guide", response_model=InsuranceInvoiceGuideOut)
async def invoice_guide(db: AsyncSession = Depends(get_db), _user: User = Depends(get_current_user)):
    """
    راهنمای «پیگیری فاکتورهای ارسالی» (متن ساده با لینک) برای صفحه‌ی بیمه تکمیلی پرسنل. دسترسی: هر کاربر واردشده؛
    مستقل از فعال بودن ثبت‌نام (پیگیری فاکتور بعد از بسته شدن ثبت‌نام هم لازم است). ویرایش: تنظیمات بیمه (PUT /settings).
    """
    settings = await InsuranceService(db).get_settings()
    return {"text": settings.get("invoice_guide", "")}


@router.put("/me", response_model=InsuranceRegistrationOut)
async def save_my_insurance(
    payload: InsuranceRegistrationIn,
    contract_id: int = 1,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """فرم ثبت‌نام را ذخیره می‌کند؛ ماژول غیرفعال → 403، خطای اعتبارسنجی → 400."""
    employee = await _require_employee(db, current_user)
    try:
        return await InsuranceService(db, contract_id).save(employee, payload)
    except InsuranceDisabledError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    except (InsuranceError, ValueError) as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/me/documents", response_model=InsuranceDocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_my_document(
    file: UploadFile = File(...),
    contract_id: int = 1,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """یک فایل مدرک (multipart) را برای پرسنل جاری ذخیره می‌کند و رکورد مدرک را برمی‌گرداند."""
    employee = await _require_employee(db, current_user)
    content = await file.read()
    try:
        return await InsuranceService(db, contract_id).upload_document(
            employee, file.filename or "", file.content_type or "", content
        )
    except InsuranceDisabledError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    except InsuranceError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.delete("/me/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_document(
    document_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """مدرک متعلق به پرسنل جاری را حذف می‌کند؛ اگر مدرک مال او نباشد 404."""
    employee = await _require_employee(db, current_user)
    if not await InsuranceService(db).delete_own_document(document_id, employee.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="مدرک یافت نشد")


@router.get("/documents/{document_id}")
async def download_document(
    document_id: int,
    inline: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    بایت‌های مدرک را با MIME واقعی آن برمی‌گرداند.
    inline=true برای نمایش در مرورگر (پیش‌نمایش)، وگرنه دانلود.
    دسترسی: صاحب مدرک، یا کسی که insurance.view/manage را برای سایتِ پرسنل صاحب مدرک دارد
    (مسئول بیمه‌ی یک سایت مدارک سایت‌های دیگر را نمی‌بیند).
    """
    # سایت‌های مجاز کاربر (None = همه)؛ پرسنل عادی بدون مجوز مجموعه‌ی خالی دارد و فقط مدارک خودش را می‌گیرد
    view_sites = await get_sites_with_permission(db, current_user, "insurance.view")
    manage_sites = await get_sites_with_permission(db, current_user, "insurance.manage")
    allowed = None if view_sites is None or manage_sites is None else (view_sites | manage_sites)
    doc = await InsuranceService(db).get_document_for_download(document_id, current_user.employee_id, allowed)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="مدرک یافت نشد")
    disposition = "inline" if inline else "attachment"
    # نام ASCII برای مرورگرهای قدیمی؛ نام کامل UTF-8 در filename*
    safe_name = doc.file_name.encode("ascii", "ignore").decode() or f"document-{doc.id}"
    return Response(
        content=await fs.required(doc, "insurance"),
        media_type=doc.content_type,
        headers={
            "Content-Disposition": f"{disposition}; filename=\"{safe_name}\"; filename*=UTF-8''{_url_quote(doc.file_name)}",
            "X-Content-Type-Options": "nosniff",  # مرورگر نوع فایل را حدس نزند
            "Content-Security-Policy": "sandbox",  # اجرای اسکریپت داخل PDF/SVG نمایش‌داده‌شده مسدود شود
        },
    )


def _url_quote(value: str) -> str:
    """رشته را برای استفاده در هدر filename* درصدی (percent-encoding) می‌کند."""
    from urllib.parse import quote

    return quote(value)


# ---------- مدیریت ----------


async def _require_org_wide_insurance_manage(db: AsyncSession, user: User) -> None:
    """
    تنظیمات ماژول (نرخ‌ها، نکات، فعال بودن کلی) بین همه‌ی سایت‌ها مشترک است؛ خواندن/تغییر آن فقط با
    insurance.manage سراسری (یا superuser). مدیر یک سایت فقط /insurance/sites خودش را کنترل می‌کند. وگرنه 403.
    """
    if await get_sites_with_permission(db, user, "insurance.manage") is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="تنظیمات بیمه تکمیلی بین همه‌ی سایت‌ها مشترک است و فقط با مجوز insurance.manage برای همه‌ی سایت‌ها در دسترس است",
        )


@router.get("/settings", response_model=InsuranceSettingsOut)
async def get_settings(
    db: AsyncSession = Depends(get_db), current_user: User = Depends(require_permission("insurance.manage"))
):
    """
    تنظیمات مشترک ماژول (جدول نرخ، نکات، متن اطلاعیه‌ی رد) برای صفحه‌ی مدیریت. هر دارنده‌ی insurance.manage می‌بیند
    (مدیر یک سایت هم، تا صفحه‌ی تنظیمات و کلید سایت خودش باز شود)؛ editable فقط برای insurance.manage همه‌ی سایت‌ها.
    """
    settings = await InsuranceService(db).get_settings()
    settings["editable"] = await get_sites_with_permission(db, current_user, "insurance.manage") is None
    return settings


@router.put("/settings", response_model=InsuranceSettingsOut)
async def update_settings(
    payload: InsuranceSettingsIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("insurance.manage")),
):
    """فقط فیلدهای ارسال‌شده در بدنه را تغییر می‌دهد و تنظیمات کامل جدید را برمی‌گرداند. فقط insurance.manage سراسری (وگرنه 403)."""
    await _require_org_wide_insurance_manage(db, current_user)
    try:
        return await InsuranceService(db).update_settings(payload.model_dump(exclude_unset=True))
    except InsuranceError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/sites", response_model=list[InsuranceSiteStatusOut])
async def list_site_statuses(
    db: AsyncSession = Depends(get_db), current_user: User = Depends(require_permission("insurance.manage"))
):
    """وضعیت فعال/غیرفعال ثبت‌نام در سایت‌هایی که کاربر برایشان insurance.manage دارد (سراسری → همه)."""
    sites = await get_sites_with_permission(db, current_user, "insurance.manage")
    return await InsuranceService(db).list_site_statuses(sites)


@router.put("/sites/{site_id}", response_model=list[InsuranceSiteStatusOut])
async def set_site_status(
    site_id: int,
    payload: InsuranceSiteStatusIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("insurance.manage")),
):
    """فعال/غیرفعال کردن ثبت‌نام برای یک سایت؛ فقط با insurance.manage برای همان سایت (یا سراسری). خروجی فهرست به‌روز."""
    await require_site_permission(db, current_user, site_id, "insurance.manage")
    if await db.get(Site, site_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="سایت یافت نشد")
    service = InsuranceService(db)
    await service.set_site_enabled(site_id, payload.enabled)
    return await service.list_site_statuses(await get_sites_with_permission(db, current_user, "insurance.manage"))


async def _insurance_scopes(db: AsyncSession, user: User):
    managed = await get_sites_with_permission(db, user, "insurance.manage")
    if managed is None:
        return None, None
    viewed = await get_sites_with_permission(db, user, "insurance.view")
    allowed = None if viewed is None else viewed | managed
    if allowed is not None and not allowed:
        raise HTTPException(403, "اجازه مشاهده ثبت‌نام‌های بیمه را ندارید")
    return allowed, managed


async def _accessible_sites(db: AsyncSession, user: User) -> set[int] | None:
    allowed, _ = await _insurance_scopes(db, user)
    return allowed


RegistrationFilter = Literal["", "latest_changes", "non_dependent", "with_documents", "rejected", "left", "left_unreviewed"]


@router.get("/registrations", response_model=InsuranceListOut)
async def list_registrations(
    search: str | None = None,
    site_id: int | None = None,
    member_filter: RegistrationFilter | None = None,
    page: int = 1,
    page_size: int = 25,
    contract_id: int = 1,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    فهرست ثبت‌نام‌ها با جستجو و صفحه‌بندی، محدود به سایت‌های مجاز و فیلتر اختیاری site_id.
    member_filter: non_dependent (دارای عضو غیر تحت کفالت) / with_documents / rejected (مدرک ردشده).
    """
    sites = await _accessible_sites(db, current_user)
    # فیلتر سایت درخواستی فقط داخل سایت‌های مجاز اعمال می‌شود
    if site_id is not None:
        sites = {site_id} if sites is None else (sites & {site_id})
    sites = await policy_scope(db, contract_id, sites)
    page_size = min(max(page_size, 1), 200)  # اندازه صفحه بین ۱ تا ۲۰۰
    return await InsuranceService(db, contract_id).list_registrations(
        sites, search, max(page, 1), page_size, member_filter
    )


@router.get("/registrations/{registration_id}", response_model=InsuranceRegistrationOut)
async def get_registration(
    registration_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """جزئیات یک ثبت‌نام با اعضا و مدارک؛ خارج از سایت‌های مجاز → 404."""
    sites = await _accessible_sites(db, current_user)
    registration = await InsuranceService(db).get_registration_by_id(registration_id, sites)
    if registration is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ثبت‌نام یافت نشد")
    return registration


@router.post(
    "/registrations/{registration_id}/members/{member_id}/reject-document",
    response_model=InsuranceRejectDocumentOut,
)
async def reject_member_document(
    registration_id: int,
    member_id: int,
    background_tasks: BackgroundTasks,
    payload: InsuranceRejectDocumentIn | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("insurance.manage")),
):
    """
    مدرک کفالت یک عضو را رد می‌کند: فایل حذف و اطلاعیه («مدرک ارائه‌شده برای ... مورد تأیید نیست») همراه
    Push برای ثبت‌نام‌کننده فرستاده می‌شود. مجوز: insurance.manage برای سایت آن پرسنل.
    خطاها: 404 ثبت‌نام/عضو یافت نشد یا خارج از سایت‌ها، 400 عضو مدرک ندارد.
    """
    sites = await get_sites_with_permission(db, current_user, "insurance.manage")
    try:
        result = await InsuranceService(db).reject_document(
            registration_id,
            member_id,
            sites,
            current_user,
            title=payload.title if payload else None,
            body=payload.body if payload else None,
        )
    except InsuranceError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ثبت‌نام یا عضو یافت نشد")
    member_name, notice_id = result
    return InsuranceRejectDocumentOut(member_name=member_name, notice_id=notice_id)


@router.delete("/registrations/{registration_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_registration(
    registration_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("insurance.manage")),
):
    """ثبت‌نام را با همه‌ی اعضا و مدارکش حذف می‌کند (فقط در سایت‌هایی که insurance.manage دارد)."""
    sites = await get_sites_with_permission(db, current_user, "insurance.manage")
    registration = await InsuranceService(db).get_registration_by_id(registration_id, sites)
    if registration is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ثبت‌نام یافت نشد")
    await InsuranceService(db, registration.contract_id).delete_registration(registration.employee_id)


@router.get("/export")
async def export_registrations(
    site_id: int | None = None,
    contract_id: int = 1,
    member_filter: RegistrationFilter | None = None,
    search: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """فایل Excel ثبت‌نام‌های سایت‌های مجاز را با نام زمان‌دار برای دانلود برمی‌گرداند."""
    sites = await _accessible_sites(db, current_user)
    if site_id is not None:
        sites = {site_id} if sites is None else (sites & {site_id})
    sites = await policy_scope(db, contract_id, sites)
    content = await InsuranceService(db, contract_id).export_xlsx(sites, member_filter, search)
    filename = f"insurance_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------- ترک کار (Migration 116) ----------


@router.post("/registrations/{registration_id}/review-left", status_code=status.HTTP_204_NO_CONTENT)
async def review_left(
    registration_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """
    هشدار ترک کار یک ثبت‌نام را «بررسی شد» می‌کند (شمارنده‌ی منوی بیمه کم می‌شود؛ ثبت‌نام حذف نمی‌شود).
    دسترسی: insurance.view یا insurance.manage برای سایت آن پرسنل؛ خارج از سایت‌ها → 404.
    """
    sites = await _accessible_sites(db, current_user)
    if not await InsuranceService(db).review_left(registration_id, sites, current_user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ثبت‌نام یافت نشد")


# ---------- ثبت‌نام اختصاصی افراد خاص (Migration 116) ----------


@router.get("/grants", response_model=list[InsuranceGrantOut])
async def list_grants(
    page: int | None = None,
    include_past: bool = False,
    contract_id: int = 1,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("insurance.manage")),
):
    """بازه‌های ثبت‌نام اختصاصی جاری و آینده (include_past → قبلی‌ها هم) در سایت‌هایی که insurance.manage دارد."""
    sites = await get_sites_with_permission(db, current_user, "insurance.manage")
    return await InsuranceService(db, contract_id).list_grants(
        await policy_scope(db, contract_id, sites), include_past, page
    )


@router.post("/grants", response_model=InsuranceGrantOut, status_code=status.HTTP_201_CREATED)
async def add_grant(
    payload: InsuranceGrantIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("insurance.manage")),
):
    """
    ثبت‌نام/ویرایش را برای یک پرسنل در یک بازه باز می‌کند، حتی اگر ثبت‌نام سایتش بسته باشد.
    مجوز: insurance.manage برای سایت آن پرسنل. خطا: 404 پرسنل، 400 بازه‌ی نامعتبر.
    """
    employee = await db.get(Employee, payload.employee_id)
    if employee is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="پرسنل یافت نشد")
    await require_site_permission(db, current_user, employee.site_id, "insurance.manage")
    service = InsuranceService(db, payload.contract_id)
    try:
        grant = await service.add_grant(employee, payload.starts_at, payload.ends_at, payload.note, current_user)
    except InsuranceError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return (await service.list_grants({employee.site_id}, include_past=True, grant_id=grant.id))[0]


@router.delete("/grants/{grant_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_grant(
    grant_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("insurance.manage")),
):
    """حذف یک بازه‌ی ثبت‌نام اختصاصی (ثبت‌نام انجام‌شده دست نمی‌خورد)؛ خارج از سایت‌ها → 404."""
    sites = await get_sites_with_permission(db, current_user, "insurance.manage")
    if not await InsuranceService(db).delete_grant(grant_id, sites):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="بازه یافت نشد")


async def policy_scope(db, cid, sites):
    c = await db.scalar(periods.policy_query().where(periods.Contract.id == cid))
    if not c:
        raise HTTPException(404, "دوره یافت نشد.")
    if periods.undated(c):
        return sites
    ids = set(c.config["sites"])
    return ids if sites is None else ids & sites


@router.get("/contracts")
async def list_contracts(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    allowed, managed = await _insurance_scopes(db, user)
    rows = await periods.contracts(db)
    if not rows:
        return []
    result = []
    ids = allowed
    if ids is None and any(periods.undated(c) for c in rows):
        ids = set(await db.scalars(select(Site.id).where(Site.is_active.is_(True))))
    pending_stmt = (
        select(periods.Activity.contract_id, func.count())
        .join(Employee, Employee.id == periods.Activity.employee_id)
        .where(periods.Activity.state == "pending")
        .group_by(periods.Activity.contract_id)
    )
    if allowed is not None:
        pending_stmt = pending_stmt.where(Employee.site_id.in_(allowed))
    pending = dict((await db.execute(pending_stmt)).all())
    for c in rows:
        cfg = dict(c.config)
        imported = periods.undated(c)
        cfg["undated"] = imported
        cfg["editable"] = managed is None or (not imported and set(cfg["sites"]) <= managed)
        cfg.pop("manager", None)
        if allowed is not None and not imported:
            cfg["sites"] = sorted(set(cfg["sites"]) & allowed)
            if not cfg["sites"]:
                continue
        if imported:
            archived = bool(ids) and all(periods.closed(c, rows, sid, periods.today()) for sid in ids)
        else:
            archived = periods.parse(cfg["end"]) < periods.today()
        cfg["pending"] = pending.get(c.id, 0)
        cfg["current"] = not archived and (imported or periods.parse(cfg["opens"]) <= periods.today())
        result.append(dict(id=c.id, title=c.title, archived=archived, **cfg))
    return result


@router.put("/contracts/legacy")
async def update_legacy_contract(
    payload: LegacyContractIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_permission("insurance.manage")),
):
    await _require_org_wide_insurance_manage(db, user)
    return await periods.update_legacy(db, payload, user)


@router.post("/contracts")
async def create_contract(
    payload: ContractIn,
    contract_id: int | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_permission("insurance.manage")),
):
    allowed = await get_sites_with_permission(db, user, "insurance.manage")
    return await periods.create_policy(InsuranceService(db), payload, allowed, user, contract_id)


@router.post("/me/actions")
async def my_action(
    contract_id: int,
    payload: InsuranceAction,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    emp = await _require_employee(db, user)
    return await periods.employee_action(InsuranceService(db, contract_id), emp, payload)


@router.get("/activity")
async def activity(
    contract_id: int,
    kind: str = "",
    page: int = 1,
    search: str = "",
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    sites = await policy_scope(db, contract_id, await _accessible_sites(db, user))
    A = periods.Activity
    stmt = (
        select(A, Employee.personnel_code, Employee.first_name, Employee.last_name, func.count().over())
        .join(Employee, Employee.id == A.employee_id)
        .where(A.contract_id == contract_id, A.kind.in_(periods.VISIBLE))
    )
    if sites is not None:
        stmt = stmt.where(Employee.site_id.in_(sites))
    if search.strip():
        term = f"%{search.strip()[:100]}%"
        stmt = stmt.where(
            Employee.personnel_code.ilike(term) | Employee.first_name.ilike(term) | Employee.last_name.ilike(term)
        )
    if kind == "pending":
        stmt = stmt.where(A.state == "pending")
    elif kind == "new":
        stmt = stmt.where(A.state == "new")
    elif kind:
        stmt = stmt.where(A.kind == kind)
    rows = (
        await db.execute(stmt.order_by(A.id.desc()).offset((max(1, min(page, 1000000)) - 1) * 20).limit(20))
    ).all()
    return {
        "total": rows[0][-1] if rows else 0,
        "items": [
            dict(id=a.id, kind=a.kind, state=a.state, at=a.created_at, employee=f"{fn} {ln} ({code})", data=a.data)
            for a, code, fn, ln, _ in rows
        ],
    }


@router.post("/activity/{event_id}")
async def decide(
    event_id: int,
    payload: InsuranceAction,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_permission("insurance.manage")),
):
    sites = await get_sites_with_permission(db, user, "insurance.manage")
    return await periods.decide(db, event_id, payload, sites, user)


@router.post("/registrations/{registration_id}/coverage")
async def coverage(
    registration_id: int,
    payload: InsuranceAction,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_permission("insurance.manage")),
):
    sites = await get_sites_with_permission(db, user, "insurance.manage")
    R = periods.Registration
    reg = await db.scalar(select(R).where(R.id == registration_id).with_for_update())
    if not reg or not reg.insurance_no:
        raise HTTPException(404, "ثبت‌نام یافت نشد.")
    emp = await db.get(Employee, reg.employee_id)
    if sites is not None and emp.site_id not in sites:
        raise HTTPException(403, "سایت غیرمجاز است.")
    c = await periods.get_policy(db, reg.contract_id, emp.site_id, writable=True)
    if payload.action == "restore" and reg.withdrawn_at:
        reg.withdrawn_at = None
        await periods.record(
            db, c.id, emp.id, "registered", "بازگردانی ثبت‌نام", by=user.id, registration_id=reg.id
        )
    elif payload.action == "coverage" and payload.date and not reg.withdrawn_at:
        value = periods.parse(payload.date)
        if not periods.undated(c) and not periods.parse(c.config["start"]) <= value <= periods.parse(c.config["end"]):
            raise HTTPException(422, "تاریخ باید داخل دورهٔ قرارداد باشد.")
        old = reg.coverage_start
        reg.coverage_start = periods.jalali(value)
        if old != reg.coverage_start:
            await periods.record(
                db,
                c.id,
                emp.id,
                "coverage",
                "تعیین شروع پوشش",
                state="done",
                by=user.id,
                registration_id=reg.id,
                changes=[["شروع پوشش", old, reg.coverage_start]],
            )
    else:
        raise HTTPException(409, "تاریخ یا وضعیت ثبت‌نام معتبر نیست.")
    await db.commit()
    return {"ok": True}
