"""
Endpoint های مدیریت Site ها (/sites).

شامل: فهرست و ایجاد/فعال‌سازی/حذف سایت، تنظیم GPS، اتصال دیتابیس منبع هر سایت،
کشف ساختار دیتابیس و پیشنهاد نگاشت، نگاشت ستون‌های پرسنل و نگاشت جدول تردد.
"""
from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.site_settings_revision import check_revision, snapshot
from app.core.deps import get_current_user, require_permission
from app.core.org_tree import OrgTreeError
from app.core.site_access import get_sites_with_permission
from app.db.session import get_db
from app.models.employee import EmployeeMapping
from app.models.user import User
from app.schemas.site import (
    AttendanceMappingIn,
    AttendanceMappingOut,
    EmployeeMappingIn,
    EmployeeMappingOut,
    OrgPreviewOut,
    SiteActiveUpdate,
    SiteConnectionActiveUpdate,
    SiteConnectionIn,
    SiteConnectionOut,
    SiteCreate,
    SiteGpsLocationIn,
    SiteOut,
)
from app.services.schema_discovery_service import SchemaDiscoveryError, discover_site_schema, suggest_mapping_for_table
from app.services.site_service import SiteService
from app.sync_engine.sync_service import SyncError, SyncService

router = APIRouter()


@router.get("", response_model=list[SiteOut])
async def list_sites(
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """
    فهرست همه سایت‌ها (نام/کد/وضعیت/GPS) را برمی‌گرداند.
    دسترسی: هر کاربر لاگین‌شده؛ اطلاعات حساس (اتصال دیتابیس، پسورد) در Endpoint های محافظت‌شده جداست.
    """
    return await SiteService(db).list_sites()


@router.get("/my-accessible")
async def my_accessible_sites(
    permission: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    include_unrestricted_sites: bool = False,
):
    """فیلتر سایت گزارش‌ها. با پرچم اختیاری، فهرست برای دسترسی سراسری هم در همین پاسخ برمی‌گردد."""
    accessible = await get_sites_with_permission(db, current_user, permission)
    if accessible is None and not include_unrestricted_sites:
        return {"unrestricted": True, "sites": []}
    sites = await SiteService(db).list_sites(accessible)
    return {"unrestricted": accessible is None, "sites": [SiteOut.model_validate(s) for s in sites]}


@router.post("", response_model=SiteOut)
async def create_site(
    payload: SiteCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("sites.manage")),
):
    """یک سایت جدید می‌سازد و آن را برمی‌گرداند. مجوز: sites.manage سراسری (انتصاب سایتی → 403)."""
    if await get_sites_with_permission(db, current_user, "sites.manage") is not None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="ساخت سایت جدید فقط با مجوز sites.manage برای همه‌ی سایت‌ها ممکن است")
    return await SiteService(db).create_site(payload)


@router.patch("/{site_id}", response_model=SiteOut)
async def update_site_active(
    site_id: int,
    payload: SiteActiveUpdate,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
):
    """
    یک Site را فعال/غیرفعال می‌کند (بدون حذف داده‌ها)؛ با غیرفعال‌شدن، Sync خودکار آن هم خاموش می‌شود.
    مجوز: sites.manage برای همان سایت. خطا: 404 اگر سایت پیدا نشود.
    """
    site = await SiteService(db).set_active(site_id, payload.is_active)
    if site is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="سایت یافت نشد")
    return site


@router.get("/{site_id}/gps", response_model=SiteOut)
async def get_site_gps_location(
    site_id: int, response: Response,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
):
    """Read only the selected site and GPS snapshot, not the full directory."""
    from app.models.site import Site
    site = await db.get(Site, site_id)
    if site is None:
        raise HTTPException(404, "سایت یافت نشد")
    return snapshot(response, site_id, "gps", site)


@router.put("/{site_id}/gps", response_model=SiteOut)
async def update_site_gps_location(
    site_id: int,
    response: Response,
    payload: SiteGpsLocationIn,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
    x_settings_revision: str | None = Header(default=None),
):
    """
    موقعیت GPS + شعاع مجاز این سایت را تنظیم می‌کند — برای «حضور دوره‌ای» و
    «ثبت ورود/خروج آزمایشی». برای پاک‌کردن (غیرفعال‌کردن محدودیت مکانی این
    سایت)، هر سه فیلد را null بفرستید. مجوز: sites.manage برای همان سایت؛ خطای 404 اگر سایت پیدا نشود.
    """
    await check_revision(db, site_id, "gps", x_settings_revision)
    site = await SiteService(db).set_gps_location(
        site_id, payload.gps_latitude, payload.gps_longitude, payload.gps_radius_meters
    )
    if site is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="سایت یافت نشد")
    return snapshot(response, site_id, "gps", site)


@router.delete("/{site_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_site(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
):
    """
    حذف کامل و برگشت‌ناپذیر یک Site — همراه با تمام واحدهای سازمانی، پرسنل،
    اتصال دیتابیس و Mapping آن (به‌خاطر CASCADE در سطح دیتابیس). فرانت‌اند باید
    پیش از فراخوانی این Endpoint، تأییدیه صریح (مثل تایپ‌کردن «DELETE») از Admin بگیرد.
    مجوز: sites.manage برای همان سایت. خطا: 404 اگر سایت پیدا نشود.
    """
    deleted = await SiteService(db).delete_site(site_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="سایت یافت نشد")


# ---------- Site Connection ----------

@router.get("/{site_id}/connection", response_model=SiteConnectionOut | None)
async def get_connection(
    site_id: int,
    response: Response,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
):
    """اطلاعات اتصال دیتابیس منبع سایت (بدون رمز) یا null را برمی‌گرداند. مجوز: sites.manage برای همان سایت."""
    return snapshot(response, site_id, "connection", await SiteService(db).get_connection(site_id))


@router.get("/{site_id}/discover-schema")
async def discover_schema(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
):
    """
    کشف کامل ساختار دیتابیس این سایت (فقط خواندن فراداده - جدول‌ها،
    ستون‌ها، نوع‌داده‌ها، کلیدهای خارجی رسماً تعریف‌شده) - برای کمک به
    تنظیم Mapping ها بدون نیاز به ابزار جدا (SSMS/pgAdmin/...). هیچ داده
    واقعی خوانده یا نوشته نمی‌شود. مجوز: sites.manage برای همان سایت.
    خطاها: 404 اگر اتصال تعریف نشده باشد، 400 اگر اتصال/کشف ساختار با خطا مواجه شود.
    """
    conn = await SiteService(db).get_connection(site_id)
    if conn is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="برای این سایت هنوز اتصال دیتابیسی تعریف نشده است"
        )
    try:
        return await discover_site_schema(conn)
    except SchemaDiscoveryError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


class SuggestMappingRequest(BaseModel):
    """بدنه POST /sites/{id}/suggest-mapping: نام جدول، ستون‌های آن و مفهوم‌های موردنیاز."""

    table_name: str
    columns: list[str]
    concepts: list[str]


@router.post("/{site_id}/suggest-mapping")
async def suggest_mapping_for_site(
    site_id: int,
    payload: SuggestMappingRequest,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
):
    """
    پیشنهاد نگاشت برای یک جدول مشخص - ابتدا بر اساس نام ستون (بدون هیچ
    اتصال دیتابیسی)، و فقط برای مفاهیمی که چیزی پیدا نشد، با نمونه‌گیری
    چند مقدار واقعی از ستون‌های هنوز بلاتکلیف (نیازمند اتصال واقعی به
    دیتابیس این سایت). فقط یک پیشنهاد است؛ تأیید نهایی همیشه دستی است.
    مجوز: sites.manage برای همان سایت. خطاها: 404 بدون اتصال تعریف‌شده، 400 برای خطای اتصال.
    """
    conn = await SiteService(db).get_connection(site_id)
    if conn is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="برای این سایت هنوز اتصال دیتابیسی تعریف نشده است"
        )
    try:
        return await suggest_mapping_for_table(conn, payload.table_name, payload.columns, payload.concepts)
    except SchemaDiscoveryError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.put("/{site_id}/connection", response_model=SiteConnectionOut)
async def upsert_connection(
    site_id: int,
    response: Response,
    payload: SiteConnectionIn,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
    x_settings_revision: str | None = Header(default=None),
):
    """
    اتصال دیتابیس منبع سایت را می‌سازد یا ویرایش می‌کند (رمز خالی در ویرایش یعنی حفظ رمز قبلی).
    مجوز: sites.manage برای همان سایت. خطا: 400 اگر برای اتصال جدید رمز داده نشود.
    """
    await check_revision(db, site_id, "connection", x_settings_revision)
    try:
        return snapshot(response, site_id, "connection", await SiteService(db).upsert_connection(site_id, payload))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.delete("/{site_id}/connection", status_code=status.HTTP_204_NO_CONTENT)
async def delete_connection(
    site_id: int,
    response: Response,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
    x_settings_revision: str | None = Header(default=None),
):
    """اتصال دیتابیس منبع سایت را (در صورت وجود) حذف می‌کند. مجوز: sites.manage برای همان سایت."""
    await check_revision(db, site_id, "connection", x_settings_revision)
    await SiteService(db).delete_connection(site_id)
    snapshot(response, site_id, "connection", None)


@router.patch("/{site_id}/connection/status", response_model=SiteConnectionOut)
async def update_connection_active(
    site_id: int,
    payload: SiteConnectionActiveUpdate,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sync.manage", site_scoped=True)),
):
    """
    همگام‌سازی خودکار این Site را روشن/خاموش می‌کند (بدون تغییر اطلاعات اتصال).
    مجوز: sync.manage برای همان سایت. خطا: 404 اگر اتصال تعریف نشده باشد.
    """
    conn = await SiteService(db).set_connection_active(site_id, payload.is_active)
    if conn is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="اتصال دیتابیس این سایت تعریف نشده است")
    return conn


# ---------- Employee Mapping ----------

@router.get("/{site_id}/mapping", response_model=EmployeeMappingOut | None)
async def get_mapping(
    site_id: int,
    response: Response,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
):
    """نگاشت ستون‌های پرسنل سایت یا null را برمی‌گرداند. مجوز: sites.manage برای همان سایت."""
    return snapshot(response, site_id, "mapping", await SiteService(db).get_mapping(site_id))


@router.put("/{site_id}/mapping", response_model=EmployeeMappingOut)
async def upsert_mapping(
    site_id: int,
    response: Response,
    payload: EmployeeMappingIn,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
    x_settings_revision: str | None = Header(default=None),
):
    """
    نگاشت ستون‌های پرسنل سایت را می‌سازد یا جایگزین می‌کند. مجوز: sites.manage برای همان سایت.
    واحد ریشه‌ای که ریشه‌ی سایت هم‌منبع دیگری هم باشد → 400.
    """
    await check_revision(db, site_id, "mapping", x_settings_revision)
    try:
        return snapshot(response, site_id, "mapping", await SiteService(db).upsert_mapping(site_id, payload))
    except OrgTreeError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/{site_id}/mapping/org-preview", response_model=OrgPreviewOut)
async def preview_org_filter(
    site_id: int,
    payload: EmployeeMappingIn,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
):
    """
    پیش‌نمایش فیلتر واحد ریشه با نگاشت ارسالی (بدون ذخیره): درخت واحدهای منبع، سایت هر واحد
    و تعداد پرسنل فعال هر سایت. مجوز: sites.manage برای همان سایت. نبود اتصال → 400؛
    خطای اتصال به منبع → 502؛ خطای تنظیمات در فیلد error پاسخ برمی‌گردد.
    """
    mapping = EmployeeMapping(site_id=site_id, **payload.model_dump())  # نمونه‌ی ذخیره‌نشده
    try:
        return await SyncService(db).preview_org_scope(site_id, mapping)
    except SyncError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:  # noqa: BLE001 - خطای اتصال/کوئری منبع
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"خواندن دیتابیس منبع ناموفق بود: {e}")


@router.delete("/{site_id}/mapping", status_code=status.HTTP_204_NO_CONTENT)
async def delete_mapping(
    site_id: int,
    response: Response,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
    x_settings_revision: str | None = Header(default=None),
):
    """نگاشت پرسنل سایت را (در صورت وجود) حذف می‌کند. مجوز: sites.manage برای همان سایت."""
    await check_revision(db, site_id, "mapping", x_settings_revision)
    await SiteService(db).delete_mapping(site_id)
    snapshot(response, site_id, "mapping", None)


@router.get("/{site_id}/attendance-mapping", response_model=AttendanceMappingOut | None)
async def get_attendance_mapping(
    site_id: int,
    response: Response,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
):
    """نگاشت جدول تردد سایت یا null را برمی‌گرداند. مجوز: sites.manage برای همان سایت."""
    return snapshot(response, site_id, "attendance-mapping", await SiteService(db).get_attendance_mapping(site_id))


@router.put("/{site_id}/attendance-mapping", response_model=AttendanceMappingOut)
async def upsert_attendance_mapping(
    site_id: int,
    response: Response,
    payload: AttendanceMappingIn,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
    x_settings_revision: str | None = Header(default=None),
):
    """
    نگاشت جدول تردد (و تقویم/ستون‌های تکمیلی) سایت را می‌سازد یا به‌روز می‌کند.
    مجوز: sites.manage برای همان سایت. خطا: 400 اگر سایت هنوز اتصال دیتابیس نداشته باشد.
    """
    await check_revision(db, site_id, "attendance-mapping", x_settings_revision)
    try:
        return snapshot(response, site_id, "attendance-mapping", await SiteService(db).upsert_attendance_mapping(site_id, payload))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.delete("/{site_id}/attendance-mapping", status_code=status.HTTP_204_NO_CONTENT)
async def delete_attendance_mapping(
    site_id: int,
    response: Response,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("sites.manage", site_scoped=True)),
    x_settings_revision: str | None = Header(default=None),
):
    """نگاشت تردد سایت را حذف می‌کند و با آن گزارش تردد ماهانه این سایت غیرفعال می‌شود. مجوز: sites.manage."""
    await check_revision(db, site_id, "attendance-mapping", x_settings_revision)
    await SiteService(db).delete_attendance_mapping(site_id)
    snapshot(response, site_id, "attendance-mapping", None)
