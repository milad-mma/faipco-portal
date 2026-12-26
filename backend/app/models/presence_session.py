"""
مدل PresenceSession — مانیتورینگ زنده «آنلاین‌بودن» پرسنل با WebSocket،
دقیقاً مثل نشانگر آنلاین یک سیستم چت: لحظه وصل‌شدن = شروع Session، لحظه
قطع‌شدن (بستن تب، قطعی شبکه، هرچیز دیگر) = پایان Session، و duration_seconds
دقیقاً محاسبه‌شده است — نه یک لاگ نقطه‌ای دوره‌ای مثل GpsActivityLog.

فقط تا زمانی کار می‌کند که اپ/تب باز و WebSocket برقرار باشد؛ وقتی اپ
کاملاً بسته شود، همان لحظه به‌عنوان «پایان Session» ثبت می‌شود — نمی‌تواند
چیزی را برای زمانی که واقعاً بسته بوده رصد کند (محدودیت پلتفرم مرورگر است).
"""
from __future__ import annotations

from datetime import datetime, date

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class PresenceSession(Base):
    """یک بازه اتصال WebSocket پرسنل با آخرین موقعیت و وضعیت محدوده سایت."""
    __tablename__ = "presence_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # نوع نشست (Migration 091): "app" = اپ پرتال باز است (همه‌ی پرسنل، بدون GPS)؛
    # "gps" = «آنلاین در محیط کار»: گوشی داخل محدوده‌ی سایت و آنلاین
    kind: Mapped[str] = mapped_column(String(10), nullable=False, default="gps", server_default="gps")
    # منبع (Migration 104): "portal" = پرتال باز (WebSocket)، "background" = اپ اندروید بسته؛ بخش بومی اپ آنلاین شدن
    # گوشی داخل محدوده را گزارش می‌دهد (پایان نشست تقریبی است، حداکثر به اندازه‌ی فاصله‌ی گزارش‌های «هنوز آنلاین»)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="portal", server_default="portal")
    # زمان نشست پس‌زمینه با «کرنومتر» گوشی قابل محاسبه نبود (گوشی بین رویداد و ارسال خاموش/روشن شده)
    time_uncertain: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # زمان آخرین Heartbeat؛ نشستی که مدتی Heartbeat نگرفته (ری‌استارت سرور، قطع ناگهانی) با همین زمان بسته می‌شود
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    client: Mapped[str | None] = mapped_column(String(120), nullable=True)  # برچسب دستگاه/مرورگر
    # تا وقتی NULL است یعنی همین الان آنلاین است
    disconnected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)  # هنگام قطع اتصال محاسبه می‌شود
    # صفحه‌ی فعلی پرتال (Migration 129؛ فقط نشست «اپ»): مسیر بدون پارامتر و از کی در آن صفحه است
    current_page: Mapped[str | None] = mapped_column(String(200), nullable=True)
    page_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # آخرین موقعیت گزارش‌شده در طول Session و نتیجه بررسی محدوده
    last_latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_accuracy_meters: Mapped[float | None] = mapped_column(Float, nullable=True)
    matched_site_id: Mapped[int | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True
    )
    last_distance_meters: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_within_geofence: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    work_shift_day: Mapped[date | None] = mapped_column(Date)
    work_shift_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    work_presence_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
