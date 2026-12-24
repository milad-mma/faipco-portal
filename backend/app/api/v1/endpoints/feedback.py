"""
Endpoint های «انتقادات و پیشنهادات».

/feedback                      (POST)   ارسال انتقاد/پیشنهاد - هر کاربر لاگین‌شده (۱ پیام در دقیقه)
/feedback                      (GET)    فهرست پیام‌ها - Admin واقعی، یا دارنده مجوز
                                          feedback.view (سایت‌محور) / feedback.view_all (سراسری)
                                          قابل‌فیلتر بر اساس فرستنده، سایت، و بازه تاریخ
/feedback/{id}                 (DELETE) حذف یک پیام - فقط Admin واقعی
/feedback/{id}/replies         (GET/POST) گفتگوی یک پیام برای بازبین؛ POST فقط با feedback.reply (سایت‌محور)
/feedback/{id}/status          (PUT)    تغییر وضعیت پیگیری - feedback.reply
/feedback/mine                 (GET)    پیام‌های خودِ کاربر؛ /mine/{id} گفتگو؛ /mine/{id}/replies پاسخ فرستنده
/feedback/prohibited-phrases   (GET/POST/DELETE) - فقط Admin واقعی (superuser)

امنیتی: فرستنده همیشه از خودِ کاربر لاگین‌شده (سشن) خوانده می‌شود - هرگز
از ورودی درخواست. تشخیص الفاظ نامناسب کاملاً در Backend انجام می‌شود -
غیرقابل‌دورزدن با تغییر Frontend.
"""
from typing import Literal
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_superuser
from app.db.session import get_db
from app.models.feedback import FeedbackCategory, FeedbackStatus
from app.models.user import User
from app.schemas.feedback import (
    FeedbackListOut,
    ReferralIn,
    FeedbackMessageOut,
    FeedbackReplyIn,
    FeedbackStatusIn,
    FeedbackSubmitIn,
    FeedbackThreadOut,
    MyFeedbackItemOut,
    ProhibitedPhraseIn,
    ProhibitedPhraseOut,
)
from app.services.feedback_service import (
    FeedbackAccessDenied,
    FeedbackClosed,
    FeedbackNotFound,
    FeedbackRateLimitExceeded,
    FeedbackService,
)

from app.services import feedback_referrals as referrals

router = APIRouter()


@router.post("", status_code=status.HTTP_201_CREATED)
async def submit_feedback(
    payload: FeedbackSubmitIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    یک انتقاد/پیشنهاد/نظر از طرف کاربر جاری ثبت می‌کند. دسترسی: هر کاربر لاگین‌شده.
    خطا: 429 اگر محدودیت نرخ ارسال (۱ پیام در دقیقه) رد شود.
    """
    try:
        await FeedbackService(db).submit_feedback(
            current_user, payload.category, payload.title, payload.message, payload.is_anonymous
        )
    except FeedbackRateLimitExceeded as e:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(e))
    return {"success": True}


QueueFilter = Literal["referred", "waiting", "in_review", "answered", "closed"]


@router.get("", response_model=FeedbackListOut)
async def list_feedback(
    sender_id: int | None = Query(default=None),
    site_id: int | None = Query(default=None),
    category: FeedbackCategory | None = Query(default=None),
    is_anonymous: bool | None = Query(default=None),
    status_filter: FeedbackStatus | None = Query(default=None, alias="status"),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=200),
    queue: QueueFilter | None = None,
    q: str = Query("", max_length=150),
    until: datetime | None = None,
    options: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    فهرست پیام‌ها با فیلتر فرستنده/سایت/دسته/ناشناس/بازه تاریخ؛ خروجی صفحه‌بندی‌شده {items, total, page, page_size}.
    دسترسی: Admin واقعی یا دارنده feedback.view / feedback.view_all. خطا: 403 در نبود مجوز.
    """
    try:
        return await FeedbackService(db).get_feedback_list(
            current_user,
            sender_id=sender_id,
            site_id=site_id,
            category=category,
            is_anonymous=is_anonymous,
            status=status_filter,
            date_from=date_from,
            date_to=date_to,
            page=page,
            page_size=page_size, queue=queue, q=q, until=until, options=options,
        )
    except FeedbackAccessDenied as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


# ---------- پیام‌های خودِ کاربر (باید پیش از مسیرهای /{feedback_id} تعریف شوند) ----------


@router.get("/mine", response_model=list[MyFeedbackItemOut])
async def list_my_feedback(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """پیام‌های خودِ کاربر جاری با وضعیت، تعداد پاسخ و نشانگر «پاسخ جدید». دسترسی: هر کاربر لاگین‌شده."""
    return await FeedbackService(db).list_my_feedback(current_user)


@router.get("/mine/unread-count")
async def my_feedback_unread_count(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """تعداد پیام‌های کاربر با پاسخ بازبینِ دیده‌نشده (نشانگر داشبورد). خروجی: {count}."""
    return {"count": await FeedbackService(db).my_unread_count(current_user),
            "assigned": await referrals.pending(db, current_user.id)}


@router.get("/mine/page")
async def my_feedback_page(
    category: FeedbackCategory | None = None,
    is_anonymous: bool | None = None,
    queue: QueueFilter | None = None,
    q: str = Query("", max_length=150),
    date_from: datetime | None = None, until: datetime | None = None,
    page: int = Query(1, ge=1),
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    return await FeedbackService(db).get_feedback_list(
        current_user, personal=True, page=page, page_size=10, category=category,
        is_anonymous=is_anonymous, queue=queue, q=q, date_from=date_from, until=until,
    )


@router.get("/mine/{feedback_id}")
async def get_my_feedback_thread(
    feedback_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """گفتگوی یکی از پیام‌های خودِ کاربر {message, replies}؛ مشاهده «دیده شد» را ثبت می‌کند. خطا: 404."""
    try:
        return await FeedbackService(db).get_my_thread(current_user, feedback_id)
    except FeedbackNotFound as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/mine/{feedback_id}/replies")
async def add_my_feedback_reply(
    feedback_id: int,
    payload: FeedbackReplyIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    پاسخ فرستنده در گفتگوی پیام خودش؛ خروجی گفتگوی به‌روز. خطا: 404 نبود پیام، 409 گفتگوی بسته،
    429 محدودیت نرخ. الفاظ نامناسب مثل پیام اصلی هویت را (اگر قابلیت روشن باشد) آشکار می‌کند.
    """
    try:
        return await FeedbackService(db).add_my_reply(current_user, feedback_id, payload.body)
    except FeedbackNotFound as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except FeedbackClosed as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except FeedbackRateLimitExceeded as e:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(e))


@router.get("/assigned")
async def assigned_feedback(page: int = Query(1, ge=1), db: AsyncSession = Depends(get_db),
                            user: User = Depends(get_current_user)):
    return await referrals.page(db, user, page)


@router.get("/assigned/{feedback_id}", response_model=FeedbackThreadOut)
async def assigned_thread(feedback_id: int, db: AsyncSession = Depends(get_db),
                          user: User = Depends(get_current_user)):
    return await referrals.thread(db, user, feedback_id)


@router.post("/assigned/{feedback_id}/replies", response_model=FeedbackThreadOut)
async def assigned_reply(feedback_id: int, payload: FeedbackReplyIn,
                         db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await referrals.thread(db, user, feedback_id, payload.body)


@router.get("/{feedback_id}/referral-options")
async def referral_options(feedback_id: int, db: AsyncSession = Depends(get_db),
                           user: User = Depends(get_current_user)):
    _, site = await referrals.manageable(db, user, feedback_id)
    return await referrals.candidates(db, site, user.id)


@router.put("/{feedback_id}/referral", response_model=FeedbackThreadOut)
async def refer_feedback(feedback_id: int, payload: ReferralIn, db: AsyncSession = Depends(get_db),
                         user: User = Depends(get_current_user)):
    return await referrals.change(db, user, feedback_id, payload)


# ---------- گفتگو برای بازبین ----------


@router.get("/{feedback_id}/replies", response_model=FeedbackThreadOut)
async def get_feedback_thread(
    feedback_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """گفتگوی یک پیام برای بازبین (همان محدوده‌ی دید فهرست). خطا: 403 بدون مجوز، 404 خارج از محدوده/حذف‌شده."""
    try:
        return await FeedbackService(db).get_thread(current_user, feedback_id)
    except FeedbackAccessDenied as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    except FeedbackNotFound as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/{feedback_id}/replies", response_model=FeedbackThreadOut)
async def add_feedback_reply(
    feedback_id: int,
    payload: FeedbackReplyIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """پاسخ بازبین با نام خودش؛ وضعیت «پاسخ داده شد» و اعلان عمومی به فرستنده. دسترسی: feedback.reply برای سایت فرستنده."""
    try:
        return await FeedbackService(db).add_reviewer_reply(current_user, feedback_id, payload.body)
    except FeedbackAccessDenied as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    except FeedbackNotFound as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.put("/{feedback_id}/status", response_model=FeedbackThreadOut)
async def set_feedback_status(
    feedback_id: int,
    payload: FeedbackStatusIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """تغییر وضعیت پیگیری (جدید / در دست بررسی / پاسخ داده شد / بسته). دسترسی: feedback.reply برای سایت فرستنده."""
    try:
        return await FeedbackService(db).set_status(current_user, feedback_id, payload.status)
    except FeedbackAccessDenied as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    except FeedbackNotFound as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.delete("/{feedback_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_feedback(
    feedback_id: int,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(require_superuser),
):
    """یک پیام را حذف نرم می‌کند. دسترسی: فقط superuser. خطا: 404 اگر پیام یافت نشود. خروجی: 204."""
    deleted = await FeedbackService(db).delete_feedback(feedback_id, deleted_by_user_id=_user.id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="یافت نشد")


@router.get("/prohibited-phrases", response_model=list[ProhibitedPhraseOut])
async def list_prohibited_phrases(
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(require_superuser),
):
    """فهرست عبارات نامناسب را برمی‌گرداند. دسترسی: فقط superuser."""
    return await FeedbackService(db).list_prohibited_phrases()


@router.post("/prohibited-phrases", response_model=ProhibitedPhraseOut)
async def add_prohibited_phrase(
    payload: ProhibitedPhraseIn,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(require_superuser),
):
    """یک عبارت نامناسب جدید اضافه می‌کند. دسترسی: فقط superuser. خطا: 400 اگر عبارت تکراری باشد."""
    try:
        return await FeedbackService(db).add_prohibited_phrase(payload.phrase)
    except Exception as e:  # noqa: BLE001 - محتمل‌ترین خطا، تکراری‌بودن عبارت (Unique Constraint) است
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="این عبارت قبلاً اضافه شده است") from e


@router.delete("/prohibited-phrases/{phrase_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_prohibited_phrase(
    phrase_id: int,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(require_superuser),
):
    """یک عبارت نامناسب را حذف می‌کند. دسترسی: فقط superuser. خطا: 404 اگر یافت نشود."""
    deleted = await FeedbackService(db).delete_prohibited_phrase(phrase_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="یافت نشد")



# ---------- تنظیم آشکار شدن هویت با الفاظ نامناسب ----------


class FeedbackSettingsIn(BaseModel):
    """بدنه‌ی PUT /feedback/settings."""
    profanity_reveal_enabled: bool


@router.get("/settings")
async def get_feedback_settings(
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """
    تنظیمات عمومی انتقادات و پیشنهادات (برای همه‌ی کاربران؛ صفحه‌ی ارسال متن شرایط ناشناس را با آن انتخاب می‌کند).
    profanity_reveal_enabled: آیا الفاظ نامناسب هویت فرستنده‌ی ناشناس را آشکار می‌کند.
    """
    return {"profanity_reveal_enabled": await FeedbackService(db).is_profanity_reveal_enabled()}


@router.put("/settings")
async def put_feedback_settings(
    payload: FeedbackSettingsIn,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(require_superuser),
):
    """روشن/خاموش کردن آشکار شدن هویت با الفاظ نامناسب. فقط Admin واقعی (superuser)."""
    return {"profanity_reveal_enabled": await FeedbackService(db).set_profanity_reveal_enabled(payload.profanity_reveal_enabled)}
