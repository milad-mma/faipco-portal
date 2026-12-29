"""
Endpoint های سیستم اطلاعیه سازمانی.

/notices                      (POST)  ایجاد اطلاعیه — مجوز هر Target جداگانه بررسی می‌شود
/notices/{id}/publish          (POST)  انتشار اطلاعیه
/notices                      (GET)   لیست کامل همه اطلاعیه‌ها — نیازمند notices.view (پنل Admin)
/notices/me                   (GET)   اطلاعیه‌های قابل‌مشاهده برای کاربر جاری — با فیلتر اختیاری
                                        notice_type (فقط فیش حقوقی/کارکرد) و archived (تب آرشیو)
/notices/{id}/read             (POST)  ثبت این‌که کاربر جاری این اطلاعیه را باز/مشاهده کرد
/notices/{id}/archive          (POST)  آرشیو کردن یک اطلاعیه — فقط برای خودِ کاربر جاری
/notices/{id}/unarchive         (POST)  بازگرداندن یک اطلاعیه از آرشیو — فقط برای خودِ کاربر جاری
/notices/sent-by-me            (GET)   گزارش «چه چیزهایی به چه کسانی فرستادم» برای فرستنده
/notices/admin-report          (GET)   گزارش کامل همه اطلاعیه‌ها با فرستنده و آمار بازدید — Admin
/notices/site-report           (GET)   گزارش اطلاعیه‌های رسیده به سایت(های) تحت پوشش — فقط notices.site_report
/notices/{id}/readers          (GET)   چه کسانی این اطلاعیه را دیدند (فرستنده، Admin، notices.view یا notices.site_report)
/notices/{id}/resend-push      (POST)  ارسال دوباره Push به مخاطبانی که هنوز نخوانده‌اند — فرستنده یا Admin
/notices/stats-summary         (GET)   تعداد اطلاعیه‌های منتشرشده ۷ روز اخیر — نیازمند notices.view
/notices/available-targets     (GET)   برای فرم «اطلاعیه جدید» — Target های مجاز کاربر جاری
/notices/{id}                  (DELETE) حذف اطلاعیه — Soft-Delete، فقط فرستنده خودش یا Admin
/notices/payroll               (POST)  آپلود XML فیش حقوقی و ارسال خودکار — فقط notices.payroll
/notices/{id}/payroll/mine     (GET)   دانلود PDF فیش حقوقی خودِ کاربر جاری برای این اطلاعیه (و فقط خودش)
/notices/attendance-card               (POST)  آپلود اکسل فیش کارکرد و ارسال خودکار — فقط notices.attendance_card
/notices/{id}/attendance-card/mine     (GET)   دانلود PDF فیش کارکرد خودِ کاربر جاری برای این اطلاعیه (و فقط خودش)
/notices/{id}/attachments              (POST)  افزودن تصویر/PDF به پیش‌نویس اطلاعیه — فرستنده + notices.attachments
/notices/attachments/{attachment_id}   (GET)   نمایش/دانلود پیوست — مخاطب، فرستنده یا دارنده‌ی گزارش اطلاعیه
/notices/attachments/{attachment_id}   (DELETE) حذف پیوست از پیش‌نویس — فرستنده
"""
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.services import file_store as fs
from app.core.rate_limit import MESSAGE_RATE_LIMIT_SECONDS, check_message_rate_limit, record_message_sent
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import asyncio
import json
from pathlib import Path

from app.core.deps import get_current_user, require_permission
from app.db.session import get_db
from app.models.employee import Employee
from app.models.notice import Notice, NoticePriority, NoticeType
from app.core.site_access import get_sites_with_permission
from app.models.user import User
from app.schemas.notice import (
    AttendanceCardResultOut,
    NoticeAttachmentOut,
    NoticeCreate,
    NoticeDetailPageOut,
    NoticeOut,
    NoticePageOut,
    NoticeReaderOut,
    PayrollNoticeResultOut,
)
from app.services.notice_service import (
    ATTACHMENT_MAX_BYTES,
    NoticeAttachmentError,
    NoticePermissionError,
    NoticeService,
)
from app.services.payroll_pdf import render_payroll_receipt_pdf
from app.services.payroll_service import PayrollNoticeService
from app.services.payroll_common import PayrollParseError
from app.services.attendance_card_pdf import render_attendance_card_pdf
from app.services.attendance_card_service import AttendanceCardNoticeService
from app.services.access_gate_service import AccessGateBlocked, AccessGateService

router = APIRouter()


async def _enforce_message_rate_limit(db: AsyncSession, user_id: int) -> None:
    """
    محدودیت نرخ ارسال: هر کاربر حداکثر یک اطلاعیه در هر MESSAGE_RATE_LIMIT_SECONDS ثانیه.
    روی همه مسیرهای ارسال واقعی (انتشار متنی، فیش حقوقی، فیش کارکرد، ارسال مجدد Push) اعمال می‌شود.
    خطا: 429 همراه هدر Retry-After.
    """
    remaining = await check_message_rate_limit(db, user_id)
    if remaining is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"برای جلوگیری از ارسال پیاپی، حداکثر هر {MESSAGE_RATE_LIMIT_SECONDS} ثانیه یک اطلاعیه می‌توانید بفرستید — {int(remaining) + 1} ثانیه دیگر دوباره امتحان کنید.",
            headers={"Retry-After": str(int(remaining) + 1)},
        )


@router.post("", response_model=NoticeOut)
async def create_notice(
    payload: NoticeCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    یک اطلاعیه متنی (پیش‌نویس) می‌سازد و برمی‌گرداند. دسترسی: هر کاربر لاگین‌شده،
    ولی مجوز ارسال به هر Target جداگانه در سرویس بررسی می‌شود. خطا: 403 برای Target غیرمجاز.
    """
    try:
        return await NoticeService(db).create_notice(current_user, payload)
    except NoticePermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.post("/{notice_id}/publish", response_model=NoticeOut)
async def publish_notice(
    notice_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    اطلاعیه‌ی پیش‌نویس را منتشر می‌کند و ارسال Push را در پس‌زمینه زمان‌بندی می‌کند.
    دسترسی: فقط فرستنده‌ی اطلاعیه یا superuser. خطاها: 429 محدودیت نرخ، 403 غیرمجاز یا غیرپیش‌نویس، 404 یافت نشد.
    """
    await _enforce_message_rate_limit(db, current_user.id)
    try:
        notice = await NoticeService(db).publish_notice(notice_id, current_user)
    except NoticePermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    if notice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="اطلاعیه یافت نشد")
    # Push در تراکنش انتشار صف شده و Scheduler مسئول ارسال شبکه است.
    await record_message_sent(db, current_user.id)
    return notice


@router.get("", response_model=list[NoticeOut])
async def list_notices(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("notices.view")),
):
    """
    فهرست اطلاعیه‌ها. دسترسی: مجوز notices.view (در غیر این صورت 403). با مجوز سراسری همه‌ی
    اطلاعیه‌ها، با مجوز سایتی فقط اطلاعیه‌هایی که به همان سایت‌ها می‌رسند.
    """
    view_sites = await get_sites_with_permission(db, current_user, "notices.view")
    return await NoticeService(db).list_all(view_sites)


@router.get("/me", response_model=NoticePageOut)
async def my_notices(
    page: int = 1,
    page_size: int = 10,
    notice_type: NoticeType | None = None,
    archived: str = "exclude",
    unread_only: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    اطلاعیه‌های قابل‌مشاهده برای کاربر جاری به‌صورت صفحه‌بندی‌شده، همراه تعداد کل خوانده‌نشده‌ها.
    دسترسی: هر کاربر لاگین‌شده.
    notice_type (اختیاری): فقط اطلاعیه‌های همان نوع — برای صفحه اختصاصی
    «فقط فیش‌های حقوقی من» یا «فقط فیش‌های کارکرد من».
    archived (پیش‌فرض "exclude"): "exclude" مثل صندوق ورودی ایمیل — آرشیوشده‌ها
    کنار گذاشته می‌شوند (تب «دریافتی»)؛ "only" فقط آرشیوشده‌ها (تب «آرشیو»)؛
    "all" هیچ فیلتری — همه (ویجت «اطلاعیه‌های اخیر» در داشبورد؛ آرشیوکردن
    نباید از آنجا محوش کند).
    """
    items, total, unread_total = await NoticeService(db).list_for_user(
        current_user, page=page, page_size=page_size, notice_type=notice_type, archived=archived, unread_only=unread_only
    )
    return NoticePageOut(items=items, total=total, unread_total=unread_total)


@router.get("/me/receipt-unread")
async def my_receipt_unread(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """شمارنده‌ی کارت‌های «فیش حقوقی» و «فیش کارکرد» داشبورد: فیش‌های دیده‌نشده‌ی هر نوع برای کاربر جاری."""
    service = NoticeService(db)
    out = {}
    for key, notice_type in (("payroll", NoticeType.payroll), ("attendance_card", NoticeType.attendance_card)):
        _items, _total, unread = await service.list_for_user(current_user, page=1, page_size=1, notice_type=notice_type)
        out[key] = unread
    return out


ATTENDANCE_CARD_SAMPLE = Path(__file__).resolve().parents[3] / "assets" / "samples" / "attendance-card-sample.xlsx"


@router.get("/attendance-card/sample")
async def attendance_card_sample(_user: User = Depends(require_permission("notices.attendance_card"))):
    """فایل نمونه‌ی اکسل فیش کارکرد (فقط شیت قالب، بدون اطلاعات پرسنل). فقط با مجوز notices.attendance_card."""
    if not ATTENDANCE_CARD_SAMPLE.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="فایل نمونه پیدا نشد")
    return Response(
        content=ATTENDANCE_CARD_SAMPLE.read_bytes(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="attendance-card-sample.xlsx"'},
    )


# ---------- پیوست تصویر/PDF اطلاعیه‌ی متنی ----------


@router.post("/{notice_id}/attachments", response_model=NoticeAttachmentOut)
async def upload_notice_attachment(
    notice_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    یک تصویر یا PDF به پیش‌نویس اطلاعیه اضافه می‌کند (حداکثر ۵ فایل، هر کدام ۱۰ مگابایت).
    دسترسی: فرستنده‌ی اطلاعیه با مجوز notices.attachments برای همه‌ی سایت‌های مخاطب. خطا: 404 / 403 / 400.
    """
    content = await file.read(ATTACHMENT_MAX_BYTES + 1)
    try:
        return await NoticeService(db).add_attachment(notice_id, current_user, file.filename, content)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except NoticePermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    except NoticeAttachmentError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/attachments/{attachment_id}")
async def download_notice_attachment(
    attachment_id: int,
    download: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    محتوای پیوست (پیش‌فرض inline برای نمایش؛ download=true برای ذخیره). فقط برای کسی که اطلاعیه را می‌بیند؛
    در غیر این صورت 404 (تا وجود پیوست اطلاعیه‌های دیگران لو نرود).
    """
    attachment = await NoticeService(db).get_attachment_for_download(attachment_id, current_user)
    if attachment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="فایل یافت نشد")
    from urllib.parse import quote

    disposition = "attachment" if download else "inline"
    safe_name = attachment.file_name.encode("ascii", "ignore").decode().replace('"', "") or f"attachment-{attachment.id}"
    return Response(
        content=await fs.required(attachment, "notices"),
        media_type=attachment.content_type,
        headers={
            "Content-Disposition": f"{disposition}; filename=\"{safe_name}\"; filename*=UTF-8''{quote(attachment.file_name)}",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.delete("/attachments/{attachment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_notice_attachment(
    attachment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """حذف پیوست از پیش‌نویس اطلاعیه. دسترسی: فرستنده یا superuser. خطا: 404 / 403."""
    try:
        deleted = await NoticeService(db).delete_attachment(attachment_id, current_user)
    except NoticePermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="فایل یافت نشد")


@router.post("/{notice_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_notice_read(
    notice_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    مشاهده اطلاعیه توسط کاربر جاری را ثبت می‌کند؛ هنگام باز کردن اطلاعیه از فرانت‌اند صدا زده می‌شود. خروجی: 204.
    خطا: 404 اگر اطلاعیه وجود نداشته باشد یا به این کاربر نرسد (همان قواعد مخاطبِ فهرست اطلاعیه‌ها).
    """
    if not await NoticeService(db).mark_as_read(notice_id, current_user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="اطلاعیه یافت نشد")


@router.post("/{notice_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
async def archive_notice(
    notice_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """آرشیو کردن یک اطلاعیه دریافتی — فقط برای خودِ کاربر جاری، تأثیری روی بقیه گیرندگان ندارد."""
    await NoticeService(db).archive_notice(notice_id, current_user.id)


@router.post("/{notice_id}/unarchive", status_code=status.HTTP_204_NO_CONTENT)
async def unarchive_notice(
    notice_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """بازگرداندن یک اطلاعیه از آرشیو به صندوق عادی — فقط برای خودِ کاربر جاری."""
    await NoticeService(db).unarchive_notice(notice_id, current_user.id)


@router.get("/sent-by-me", response_model=NoticeDetailPageOut)
async def sent_by_me(
    page: int = 1,
    page_size: int = 10,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """گزارش شخصی فرستنده: چه چیزهایی به چه کسانی/واحدهایی فرستاده و چند نفر دیده‌اند (صفحه‌بندی‌شده). دسترسی: هر کاربر لاگین‌شده."""
    # محدودسازی صفحه و اندازه صفحه (حداکثر ۱۰۰)
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    items, total = await NoticeService(db).get_detailed_notices(
        sender_id=current_user.id, limit=page_size, offset=(page - 1) * page_size
    )
    return NoticeDetailPageOut(items=items, total=total)


@router.get("/admin-report", response_model=NoticeDetailPageOut)
async def admin_report(
    page: int = 1,
    page_size: int = 10,
    site_id: int | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("notices.view")),
):
    """
    گزارش کامل Admin: همه اطلاعیه‌های سیستم، فرستنده هرکدام، و آمار بازدید
    (صفحه‌بندی‌شده). site_id اختیاری: اگر داده شود، فقط اطلاعیه‌هایی که به
    همان سایت می‌رسند (از هر فرستنده‌ای) — برای نمای «سایت-محور» پنل Admin؛
    از همان منطق /site-report استفاده می‌کند، فقط این‌جا Admin خودش سایت را
    از یک Dropdown انتخاب می‌کند (نه این‌که به سایت‌های تحت مدیریتش محدود باشد).
    دسترسی: مجوز notices.view.
    """
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    # مجوز سایتی notices.view فقط سایت‌های خودش را می‌بیند (سایت خارج از آن → 403)
    view_sites = await get_sites_with_permission(db, current_user, "notices.view")
    if view_sites is not None:
        if site_id is not None and site_id not in view_sites:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="اجازه مشاهده اطلاعیه‌های این سایت را ندارید")
        items, total = await NoticeService(db).get_detailed_notices_for_sites(
            [site_id] if site_id is not None else sorted(view_sites),
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        return NoticeDetailPageOut(items=items, total=total)
    # با site_id: گزارش سایت‌محور؛ بدون آن: همه اطلاعیه‌ها از همه فرستنده‌ها
    if site_id is not None:
        items, total = await NoticeService(db).get_detailed_notices_for_sites(
            [site_id], limit=page_size, offset=(page - 1) * page_size
        )
    else:
        items, total = await NoticeService(db).get_detailed_notices(
            sender_id=None, limit=page_size, offset=(page - 1) * page_size
        )
    return NoticeDetailPageOut(items=items, total=total)


@router.get("/site-report", response_model=NoticeDetailPageOut)
async def site_report(
    page: int = 1,
    page_size: int = 10,
    site_id: int | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    گزارش «اطلاعیه‌های سایت من» — برای هر کسی که مجوز notices.site_report
    را (سراسری یا برای یک/چند سایت خاص) داشته باشد: همه اطلاعیه‌هایی که
    به سایت(های) تحت پوششش می‌رسند، از هر فرستنده‌ای (نه فقط خودِ او)،
    برخلاف /sent-by-me که فقط اطلاعیه‌های خودِ کاربر را نشان می‌دهد.
    برخلاف /admin-report، نیازمند notices.view سراسری نیست. Admin هم
    می‌تواند صدا بزند (همه سایت‌ها).

    notices.site_report یک Permission Code قابل‌تخصیص به هر نقشی است
    (طبق Migration 035، به‌طور پیش‌فرض به نقش site_manager وصل است).

    site_id (اختیاری): فیلتر «سایت-محور» — برای کسی که چند سایت را
    پوشش می‌دهد، اگر بخواهد فقط یکی را ببیند. با سایت‌های مجازش تقاطع
    گرفته می‌شود؛ نمی‌تواند سایتی خارج از دسترسش را انتخاب کند.
    خطا: 403 اگر کاربر برای هیچ سایتی مجوز notices.site_report نداشته باشد.
    """
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)

    # تعیین سایت‌های تحت پوشش کاربر: superuser یا مجوز سراسری → همه سایت‌ها
    if current_user.is_superuser:
        from app.models.site import Site

        site_result = await db.execute(select(Site.id))
        managed_site_ids = [row[0] for row in site_result.all()]
    else:
        accessible = await get_sites_with_permission(db, current_user, "notices.site_report")
        if accessible is None:
            # مجوز سراسری (یا Admin واقعی که بالا جدا مدیریت شد) — همه سایت‌ها
            from app.models.site import Site

            site_result = await db.execute(select(Site.id))
            managed_site_ids = [row[0] for row in site_result.all()]
        else:
            managed_site_ids = list(accessible)
        if not managed_site_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="شما اجازه مشاهده این گزارش را ندارید",
            )

    # فیلتر اختیاری روی یک سایت، فقط در صورتی که جزو سایت‌های مجاز باشد
    if site_id is not None:
        site_ids = [site_id] if site_id in managed_site_ids else []
    else:
        site_ids = managed_site_ids

    items, total = await NoticeService(db).get_detailed_notices_for_sites(
        site_ids, limit=page_size, offset=(page - 1) * page_size
    )
    return NoticeDetailPageOut(items=items, total=total)


async def notice_report_sites(notice_id: int, db: AsyncSession = Depends(get_db),
                              current_user: User = Depends(get_current_user)):
    """سایت‌های مجاز برای گزارش این اطلاعیه؛ None برای دسترسی کامل."""
    notice = await db.get(Notice, notice_id)
    if notice is None:
        raise HTTPException(404, "اطلاعیه یافت نشد")
    if current_user.is_superuser or notice.sender_id == current_user.id:
        return None
    sites = set()
    for permission in ("notices.view", "notices.site_report"):
        allowed = await get_sites_with_permission(db, current_user, permission)
        if allowed is None:
            return None
        sites.update(allowed)
    if sites and await NoticeService(db).notice_reaches_any_site(notice_id, sites):
        return sites
    raise HTTPException(403, "اجازه مشاهده این گزارش را ندارید")


@router.get("/{notice_id}/readers", response_model=list[NoticeReaderOut])
async def notice_readers(notice_id: int, unread: bool = False,
                         sites=Depends(notice_report_sites), db: AsyncSession = Depends(get_db)):
    return await NoticeService(db).get_notice_readers(notice_id, unread=unread, sites=sites)


@router.get("/{notice_id}/recipients/{user_id}/deliveries")
async def recipient_deliveries(notice_id: int, user_id: int, sites=Depends(notice_report_sites),
                               db: AsyncSession = Depends(get_db)):
    """سوابق ارسال این اطلاعیه به همین حساب، در محدوده گزارش."""
    from sqlalchemy import and_, cast, or_
    from sqlalchemy.dialects.postgresql import JSONB
    from app.models.push_dispatch import PushDispatchDelivery as Delivery, PushDispatchJob as Job
    from app.services.push_dispatch import dispatch_origin

    query = (select(Job.id.label("job_id"), Job.created_at, Job.key.endswith(":publish").label("initial"),
                    Delivery.id.label("delivery_id"), Delivery.subscription_id, Delivery.status, Delivery.attempts, Delivery.accepted_at,
                    Delivery.received_at, Delivery.opened_at, Delivery.next_attempt_at)
             .outerjoin(Delivery, and_(Delivery.job_id == Job.id, Delivery.user_id == user_id))
             .where(Job.notice_id == notice_id, Job.origin == dispatch_origin(),
                    or_(Delivery.id.is_not(None), cast(Job.user_ids, JSONB).contains([user_id]))))
    if sites is not None:
        query = query.where(select(User.id).join(Employee, Employee.id == User.employee_id)
                            .where(User.id == user_id, Employee.site_id.in_(sites)).exists())
    rows = await db.execute(query.order_by(Job.created_at.desc(), Job.id.desc(), Delivery.id))
    return [dict(row) for row in rows.mappings()]


@router.post("/{notice_id}/resend-push")
async def resend_notice_push(
    notice_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    site_id: int | None = None,
):
    """
    ارسال دوباره Push (بدون تغییر خودِ اطلاعیه) فقط برای مخاطبانی که هنوز آن را باز نکرده‌اند.
    دسترسی: فقط فرستنده یا Admin (بررسی در Service). مشمول همان محدودیت نرخ بقیه مسیرهای ارسال.
    خطا: 429، 404 (اطلاعیه یافت نشد)، 403 (عدم مجوز). خروجی: {"sent_count": تعداد}.
    """
    await _enforce_message_rate_limit(db, current_user.id)
    try:
        sent_count = await NoticeService(db).resend_push(notice_id, current_user, report_site_id=site_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except NoticePermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    await record_message_sent(db, current_user.id)
    return {"sent_count": sent_count}


@router.delete("/{notice_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_notice(
    notice_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    site_id: int | None = None,
):
    """
    حذف اطلاعیه (Soft-Delete): فقط فرستنده خودش یا Admin. بلافاصله از پنل همه
    مخاطبانی که آن را دریافت کرده بودند کنار می‌رود، ولی رکورد در گزارش «ارسالی
    من» و گزارش کامل Admin باقی می‌ماند. پیوست‌ها پس از ثبت حذف، از سرور پاک می‌شوند.
    خطا: 404 اگر اطلاعیه یافت نشود، 403 اگر کاربر فرستنده یا Admin نباشد.
    """
    try:
        await NoticeService(db).delete_notice(notice_id, current_user, report_site_id=site_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except NoticePermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.get("/stats-summary")
async def notices_stats_summary(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("notices.view")),
):
    """
    تعداد اطلاعیه‌های منتشرشده در ۷ روز اخیر — برای کارت آمار داشبورد Admin. دسترسی: notices.view
    (با مجوز سایتی فقط اطلاعیه‌هایی که به همان سایت‌ها می‌رسند شمرده می‌شوند).
    """
    view_sites = await get_sites_with_permission(db, current_user, "notices.view")
    count = await NoticeService(db).count_published_this_week(view_sites)
    return {"published_this_week": count}


@router.get("/available-targets")
async def available_targets(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Target هایی (سایت/دپارتمان/نقش/پرسنل/همه) که کاربر جاری مجاز به ارسال اطلاعیه به آن‌هاست؛ برای فرم «اطلاعیه جدید»."""
    return await NoticeService(db).get_available_targets(current_user)


class ResolveCodesIn(BaseModel):
    codes: list[str] = Field(default_factory=list, max_length=1000)


@router.post("/resolve-employee-codes")
async def resolve_employee_codes(
    payload: ResolveCodesIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    «پیست چند کد پرسنلی» در فیلد «ارسال به یک یا چند شخص خاص»: پرسنل فعالِ منطبق که کاربر اجازه‌ی ارسال اطلاعیه به
    آن‌ها را دارد + کدهای پیدانشده (خارج از محدوده هم «پیدا نشد»). حداکثر ۱۰۰۰ کد.
    """
    return await NoticeService(db).resolve_employee_codes(current_user, payload.codes)


# ---------- اطلاعیه فیش حقوقی (Payroll Notice) ----------


@router.post("/payroll", response_model=PayrollNoticeResultOut)
async def create_payroll_notice(
    background_tasks: BackgroundTasks,
    title: str = Form(...),
    body: str = Form(""),
    priority: NoticePriority = Form(NoticePriority.normal),
    file: UploadFile = File(
        ...,
        description="فایل فیش حقوقی — XML (ساختار SalaryReceiptItem) یا XLSX (خروجی Excel همان گزارش)، با هر نامی",
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("notices.payroll")),
):
    """
    فایل آپلود می‌شود (XML یا XLSX — بر اساس پسوند تشخیص داده می‌شود)، کد هر
    رکورد با Employee.personnel_code تطبیق داده می‌شود، و اطلاعیه بلافاصله
    فقط برای پرسنل منطبق منتشر می‌شود. کدهای پیدا نشده در پاسخ گزارش می‌شوند
    (ارسال نمی‌شوند). دسترسی: مجوز notices.payroll.
    خطا: 429 (محدودیت نرخ)، 400 (فایل نامعتبر/قابل‌تجزیه نبودن).
    """
    await _enforce_message_rate_limit(db, current_user.id)
    file_bytes = await file.read()
    # فیش فقط برای پرسنل سایت‌هایی ارسال می‌شود که فرستنده notices.payroll را برایشان دارد
    allowed_sites = await get_sites_with_permission(db, current_user, "notices.payroll")
    try:
        result = await PayrollNoticeService(db).create_payroll_notice(
            sender=current_user,
            title=title,
            body=body,
            priority=priority,
            file_bytes=file_bytes,
            filename=file.filename or "",
            site_ids=allowed_sites,
        )
    except PayrollParseError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    # Push در تراکنش ایجاد صف شده؛ ثبت زمان ارسال برای محدودیت نرخ.
    await record_message_sent(db, current_user.id)

    return PayrollNoticeResultOut(
        notice_id=result.notice.id,
        loan_review=result.loan_review, loan_duplicates=result.loan_duplicates, loan_failed=result.loan_failed,
        loan_installments_paid=result.loan_installments_paid,
        matched_employee_count=result.matched_employee_count,
        missing_codes=result.missing_codes,
        invalid_row_count=result.invalid_row_count,
        out_of_scope_codes=result.out_of_scope_codes,
    )


@router.get("/{notice_id}/payroll/mine")
async def download_my_payroll_receipt(
    notice_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    PDF فیش حقوقی خودِ کاربر جاری برای این اطلاعیه — و *فقط* خودش. هیچ
    پارامتری برای انتخاب employee_id دیگری در این Endpoint وجود ندارد؛ همیشه
    از روی current_user.employee_id خوانده می‌شود، پس دسترسی به فیش دیگران
    از این مسیر ساختاراً غیرممکن است.
    خطا: 403 (پیش‌نیاز دسترسی برقرار نیست)، 404 (اطلاعیه یا فیش یافت نشد).
    """
    # پیش‌نیاز دسترسی: اگر ادمین این اجبار را فعال کرده باشد و کاربر اطلاعیه
    # خوانده‌نشده یا ارزیابی انجام‌نشده داشته باشد، 403 می‌گیرد. Admin واقعی هرگز قفل نمی‌شود.
    try:
        await AccessGateService(db).check(current_user, "payroll_receipt")
    except AccessGateBlocked as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


    notice = await db.get(Notice, notice_id)
    if notice is None or notice.is_deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="اطلاعیه یافت نشد")

    if current_user.employee_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="فیشی برای شما یافت نشد")

    receipt = await PayrollNoticeService(db).get_my_receipt(notice_id, current_user.employee_id)
    if receipt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="فیشی برای شما یافت نشد")

    employee = await db.get(Employee, current_user.employee_id)
    from app.models.site import Site  # پرهیز از Circular Import

    site = await db.get(Site, employee.site_id) if employee else None

    # فیلدهای فیش به‌صورت JSON ذخیره شده‌اند؛ PDF در لحظه ساخته می‌شود
    fields = json.loads(receipt.fields_json)
    # رندر reportlab همگام و CPU-bound است؛ در Thread جدا تا حلقه‌ی async معطل نشود
    pdf_bytes = await asyncio.to_thread(
        render_payroll_receipt_pdf,
        notice_title=notice.title,
        employee_name=f"{employee.first_name} {employee.last_name}" if employee else "",
        personnel_code=receipt.source_personnel_code,
        site_name=site.name if site else None,
        fields=fields,
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="payroll-{notice_id}.pdf"'},
    )


@router.get("/{notice_id}/payroll/mine/print-data")
async def get_my_payroll_print_data(
    notice_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Only the logged-in employee's own receipt; browser-only printable data."""
    try:
        await AccessGateService(db).check(current_user, "payroll_receipt")
    except AccessGateBlocked as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    notice = await db.get(Notice, notice_id)
    if notice is None or notice.is_deleted or notice.notice_type != NoticeType.payroll:
        raise HTTPException(status_code=404, detail="اطلاعیه یافت نشد")
    if current_user.employee_id is None:
        raise HTTPException(status_code=404, detail="فیشی برای شما یافت نشد")
    receipt = await PayrollNoticeService(db).get_my_receipt(notice_id, current_user.employee_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail="فیشی برای شما یافت نشد")
    employee = await db.get(Employee, current_user.employee_id)
    from app.models.site import Site
    site = await db.get(Site, employee.site_id) if employee else None
    return Response(
        content=json.dumps({
            "notice_title": notice.title,
            "employee_name": f"{employee.first_name} {employee.last_name}" if employee else "",
            "personnel_code": receipt.source_personnel_code,
            "site_name": site.name if site else None,
            "fields": json.loads(receipt.fields_json),
        }, ensure_ascii=False),
        media_type="application/json; charset=utf-8",
        headers={"Cache-Control": "no-store, private", "Pragma": "no-cache"},
    )


# ---------- اطلاعیه فیش کارکرد (Attendance Card Notice) ----------


@router.post("/attendance-card", response_model=AttendanceCardResultOut)
async def create_attendance_card_notice(
    background_tasks: BackgroundTasks,
    title: str = Form(...),
    body: str = Form(""),
    priority: NoticePriority = Form(NoticePriority.normal),
    card_subtitle: str = Form(..., description="زیرعنوان ماه/سال که روی خودِ کارت چاپ می‌شود، مثلاً «تیر ماه 1405»"),
    file: UploadFile = File(..., description="فایل اکسل فیش کارکرد پرسنل"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("notices.attendance_card")),
):
    """
    فایل اکسل آپلود می‌شود، کد هر رکورد با Employee.personnel_code تطبیق
    داده می‌شود، و اطلاعیه بلافاصله فقط برای پرسنل منطبق منتشر می‌شود.
    کدهای پیدا نشده در پاسخ گزارش می‌شوند (ارسال نمی‌شوند). تعداد سطرهای
    سرستون فایل به‌صورت خودکار تشخیص داده می‌شود (نیازی به ورودی دستی نیست).
    دسترسی: مجوز notices.attendance_card. خطا: 429 (محدودیت نرخ)، 400 (فایل نامعتبر).
    """
    await _enforce_message_rate_limit(db, current_user.id)
    file_bytes = await file.read()
    # فیش کارکرد فقط برای پرسنل سایت‌هایی که فرستنده notices.attendance_card را برایشان دارد
    allowed_sites = await get_sites_with_permission(db, current_user, "notices.attendance_card")
    try:
        result = await AttendanceCardNoticeService(db).create_attendance_card_notice(
            sender=current_user,
            title=title,
            body=body,
            priority=priority,
            file_bytes=file_bytes,
            card_subtitle=card_subtitle,
            site_ids=allowed_sites,
        )
    except PayrollParseError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    # Push در تراکنش ایجاد صف شده؛ ثبت زمان ارسال برای محدودیت نرخ.
    await record_message_sent(db, current_user.id)

    return AttendanceCardResultOut(
        notice_id=result.notice.id,
        matched_employee_count=result.matched_employee_count,
        missing_codes=result.missing_codes,
        invalid_row_count=result.invalid_row_count,
        out_of_scope_codes=result.out_of_scope_codes,
    )


@router.get("/{notice_id}/attendance-card/mine")
async def download_my_attendance_card(
    notice_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    PDF فیش کارکرد خودِ کاربر جاری برای این اطلاعیه — و *فقط* خودش. دقیقاً
    همان مدل دسترسی ساختاری فیش حقوقی: همیشه از روی current_user.employee_id،
    هیچ پارامتری برای انتخاب employee_id دیگری وجود ندارد.
    خطا: 403 (پیش‌نیاز دسترسی برقرار نیست)، 404 (اطلاعیه یا کارت یافت نشد).
    """
    # پیش‌نیاز دسترسی: اگر ادمین این اجبار را فعال کرده باشد و کاربر اطلاعیه
    # خوانده‌نشده یا ارزیابی انجام‌نشده داشته باشد، 403 می‌گیرد. Admin واقعی هرگز قفل نمی‌شود.
    try:
        await AccessGateService(db).check(current_user, "attendance_card")
    except AccessGateBlocked as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


    notice = await db.get(Notice, notice_id)
    if notice is None or notice.is_deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="اطلاعیه یافت نشد")

    if current_user.employee_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="کارتی برای شما یافت نشد")

    receipt = await AttendanceCardNoticeService(db).get_my_receipt(notice_id, current_user.employee_id)
    if receipt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="کارتی برای شما یافت نشد")

    employee = await db.get(Employee, current_user.employee_id)
    fields = json.loads(receipt.fields_json)
    # رندر reportlab همگام و CPU-bound است؛ در Thread جدا تا حلقه‌ی async معطل نشود
    pdf_bytes = await asyncio.to_thread(
        render_attendance_card_pdf,
        employee_name=f"{employee.first_name} {employee.last_name}" if employee else "",
        month_year=notice.card_subtitle or notice.title,  # در نبود زیرعنوان، عنوان اطلاعیه
        fields=fields,
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="attendance-card-{notice_id}.pdf"'},
    )


@router.get("/{notice_id}/attendance-card/mine/print-data")
async def get_my_attendance_card_print_data(
    notice_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Only the logged-in employee's attendance data for browser print."""
    try:
        await AccessGateService(db).check(current_user, "attendance_card")
    except AccessGateBlocked as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    notice = await db.get(Notice, notice_id)
    if notice is None or notice.is_deleted or notice.notice_type != NoticeType.attendance_card:
        raise HTTPException(status_code=404, detail="اطلاعیه یافت نشد")
    if current_user.employee_id is None:
        raise HTTPException(status_code=404, detail="کارتی برای شما یافت نشد")
    receipt = await AttendanceCardNoticeService(db).get_my_receipt(notice_id, current_user.employee_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail="کارتی برای شما یافت نشد")
    return Response(
        content=json.dumps({
            "month_year": notice.card_subtitle or notice.title,
            "fields": json.loads(receipt.fields_json),
        }, ensure_ascii=False),
        media_type="application/json; charset=utf-8",
        headers={"Cache-Control": "no-store, private", "Pragma": "no-cache"},
    )


@router.get("/{notice_id:int}", response_model=NoticeOut)
async def received_notice(notice_id: int, db: AsyncSession = Depends(get_db),
                          current_user: User = Depends(get_current_user)):
    """اطلاعیهٔ شخصی کاربر جاری، بدون ثبت مطالعه هنگام دریافت."""
    if 0 < notice_id <= 2147483647:
        item = await NoticeService(db).received_notice(notice_id, current_user)
        if item is not None:
            return item
    raise HTTPException(status_code=404, detail="این اطلاعیه دیگر در دسترس نیست.")

@router.get("/{notice_id}/payroll-impact")
async def payroll_impact(notice_id:int, site_id:int|None=None, db:AsyncSession=Depends(get_db), current_user:User=Depends(get_current_user)):
    from app.models.payroll_receipt import PayrollMatch, PayrollReceipt
    from app.models.loan import LoanRequest
    from app.core.loan_rules import STATUS_SETTLED
    notice=await db.get(Notice,notice_id)
    if not notice or notice.notice_type!=NoticeType.payroll or notice.is_deleted:
        raise HTTPException(404,"فیش فعال یافت نشد")
    if not current_user.is_superuser and notice.sender_id!=current_user.id:
        raise HTTPException(403,"دسترسی ندارید")
    try:
        await NoticeService(db)._check_report_site(notice_id,current_user,site_id)
    except NoticePermissionError as exc:
        raise HTTPException(403,str(exc)) from exc
    rows=(await db.execute(select(PayrollMatch,LoanRequest.status).join(
        PayrollReceipt,PayrollMatch.receipt_id==PayrollReceipt.id).join(LoanRequest,PayrollMatch.request_id==LoanRequest.id)
        .where(PayrollReceipt.notice_id==notice_id,PayrollMatch.reversed_at.is_(None)))).all()
    from app.services.payroll_matching import restoration
    count=reopen=kept=0
    for match,status in rows:
        prior,_=await restoration(db,match) if match.prior_decision and not match.manual else ({},None)
        if match.manual or prior.get("paid_at"):
            kept+=1
        else:
            count+=1
            reopen+=int(status==STATUS_SETTLED)
    return dict(count=count,reopen=reopen,manual=kept)
