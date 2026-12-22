"""Compatibility endpoints for historical portal announcements.

The login dialog is retired. Keep stored settings and dismissals intact.
"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_superuser
from app.db.session import get_db
from app.models.user import User
from app.services.system_settings_service import SystemSettingsService

router = APIRouter()


class AnnouncementIn(BaseModel):
    """ورودی PUT /announcement/settings."""
    enabled: bool
    title: str
    body: str


@router.get("/current")
async def get_current_announcement(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Previously cached clients still call this endpoint on login.
    return {"enabled": False, "version": 0, "title": "", "body": "", "should_show": False}


@router.post("/dismiss")
async def dismiss_announcement(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    «دیگر نمایش نده» برای نسخه فعلی اعلان؛ نسخه ردشده روی کاربر ذخیره می‌شود.
    دسترسی: هر کاربر لاگین‌شده. دکمه «بستن» این Endpoint را صدا نمی‌زند،
    پس با بستن ساده، اعلان دفعه بعد دوباره نمایش داده می‌شود.
    """
    announcement = await SystemSettingsService(db).get_announcement()
    current_user.dismissed_announcement_version = announcement["version"]
    await db.commit()
    return {"ok": True, "dismissed_version": announcement["version"]}


@router.get("/settings")
async def get_announcement_settings(
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(require_superuser),
):
    """تنظیمات کامل اعلان (فعال بودن، عنوان، متن، نسخه) را برمی‌گرداند. دسترسی: فقط superuser."""
    return await SystemSettingsService(db).get_announcement()


@router.put("/settings")
async def update_announcement_settings(
    payload: AnnouncementIn,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(require_superuser),
):
    """
    اعلان را ذخیره می‌کند و تنظیمات جدید را برمی‌گرداند. دسترسی: فقط superuser.
    برای سازگاری با مدیران نسخهٔ قبل حفظ شده است. این متن به کاربر نمایش داده نمی‌شود.
    """
    return await SystemSettingsService(db).set_announcement(
        payload.enabled, payload.title, payload.body
    )
