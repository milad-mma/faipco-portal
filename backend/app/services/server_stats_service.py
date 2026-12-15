"""
نمونه‌برداری دوره‌ای مصرف منابع خودِ سرور (CPU/RAM/دیسک) — برای نمودار
«مصرف سرور» در پنل Admin.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from app.services.live_resources import historical
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.server_stat import ServerStat

logger = logging.getLogger("faipco.server_stats")

RETENTION_DAYS = 30


async def record_server_stats(db: AsyncSession, seconds: float = 600) -> None:
    """Save interval averages and the latest disk reading, once per interval."""
    try:
        sample = historical(seconds)
        if not sample:
            return
        stat = ServerStat(**sample)
        db.add(stat)

        # پاک‌سازی نمونه‌های قدیمی‌تر از RETENTION_DAYS — همین‌جا و همین لحظه
        # (نه یک Job جدا)، چون هزینه‌اش کم است (یک DELETE با ایندکس روی
        # recorded_at) و از رشد نامحدود این جدول در طول زمان جلوگیری می‌کند.
        cutoff = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)
        await db.execute(delete(ServerStat).where(ServerStat.recorded_at < cutoff))

        await db.commit()
    except Exception:  # noqa: BLE001 - هرگز نباید زمان‌بند اصلی برنامه را متوقف کند
        logger.exception("نمونه‌برداری مصرف سرور ناموفق بود")


async def get_server_stats(db: AsyncSession, days: int = 7) -> list[ServerStat]:
    """ورودی: Session و تعداد روز. خروجی: نمونه‌های مصرف سرور در این بازه به ترتیب زمان."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    result = await db.execute(
        select(ServerStat).where(ServerStat.recorded_at >= cutoff).order_by(ServerStat.recorded_at)
    )
    return list(result.scalars().all())
