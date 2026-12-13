"""
مدل‌های سیستم احراز هویت و RBAC.
- User: حساب ورود به پرتال؛ می‌تواند (اختیاری) به یک رکورد Employee سینک‌شده وصل باشد.
- Role: نقش (مثلاً «مدیر منابع انسانی سایت ۲»).
- Permission: مجوز اتمی (مثلاً "employees.view").
- UserRole: انتساب نقش به کاربر، با site_id اختیاری برای محدود کردن نقش به یک سایت (site_id خالی = نقش سراسری).
- RolePermission: مجوزهای هر نقش.
- UserPermission (Migration 106): مجوز مستقیم به یک کاربر، بدون نقش، با site_id اختیاری (خالی = همه‌ی سایت‌ها).
  فقط «اضافه» می‌کند؛ منع وجود ندارد. در همه‌ی بررسی‌های مجوز کنار نقش‌ها حساب می‌شود (core/permission_grants.py).
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.models.base import TimestampMixin


class User(Base, TimestampMixin):
    """حساب کاربری ورود به پرتال (جدول users)."""
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    email: Mapped[str | None] = mapped_column(String(128), unique=True, index=True, nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    # اتصال اختیاری به رکورد پرسنلی سینک‌شده (کاربر می‌تواند بدون Employee هم وجود داشته باشد؛ مثلاً Admin سیستم)
    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True
    )

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_superuser: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # دسترسی کامل بدون نیاز به نقش
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # True: کاربر (یا Admin به‌جای او) رمز واقعی تعیین کرده و ورود پرسنل فقط با «کد پرسنلی + همین رمز» ممکن است.
    # False: password_hash یک مقدار تصادفی غیرقابل‌حدس است و ورود پرسنل با «کد پرسنلی + کد ملی» انجام می‌شود.
    has_custom_password: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # آخرین نسخه‌ی اعلان تغییرات که کاربر «دیگر نمایش نده» زده؛ روی کاربر ذخیره می‌شود (نه localStorage)
    # تا با عوض کردن مرورگر یا دستگاه، اعلان ردشده دوباره نمایش داده نشود.
    dismissed_announcement_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # True: کاربر پس از ورود تا تعویض رمز (مطابق قانون قدرت رمز: حداقل ۱۰ کاراکتر + حرف کوچک + حرف بزرگ + عدد)
    # به بقیه‌ی پنل دسترسی ندارد. هنگام ساخت حساب Admin با رمز ضعیف (مثل رمز پیش‌فرض نصب)
    # یا وقتی Admin برای پرسنل رمز تعیین می‌کند، True می‌شود.
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # زمان آخرین تغییر رمز/ابطال نشست‌ها (Migration 101). توکن‌هایی که claim iat آن‌ها قبل از این زمان
    # باشد رد می‌شوند؛ پس تغییر رمز، بازنشانی توسط Admin، غیرفعال‌سازی و «خروج» همه‌ی نشست‌های باز
    # کاربر را باطل می‌کند. NULL = هیچ ابطالی ثبت نشده (همه‌ی توکن‌های معتبر پذیرفته می‌شوند).
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # سقف نشست (دستگاه) هم‌زمان اختصاصی این کاربر (Migration 115)؛ خالی = پیش‌فرض تنظیمات امنیت ورود
    max_sessions: Mapped[int | None] = mapped_column(Integer, nullable=True)

    roles: Mapped[list["UserRole"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class Role(Base, TimestampMixin):
    """تعریف یک نقش و مجوزهای آن (جدول roles)."""
    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # نقش‌های سیستمی (مثل superadmin) توسط کاربر عادی قابل حذف نیستند
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # کلید ثابت نقش پیش‌فرض (Migration 127): seed نقش را با این کلید پیدا می‌کند، پس تغییر نام نقش آن را دوباره نمی‌سازد
    system_key: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)

    permissions: Mapped[list["RolePermission"]] = relationship(
        back_populates="role", cascade="all, delete-orphan"
    )


class Permission(Base):
    """یک مجوز اتمی با کد یکتا (جدول permissions)."""
    __tablename__ = "permissions"

    id: Mapped[int] = mapped_column(primary_key=True)
    # مثال: employees.view / employees.create / notices.target.site / sites.manage
    code: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class RolePermission(Base):
    """جدول واسط نقش <-> مجوز"""
    __tablename__ = "role_permissions"
    __table_args__ = (UniqueConstraint("role_id", "permission_id", name="uq_role_permission"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), nullable=False)
    permission_id: Mapped[int] = mapped_column(
        ForeignKey("permissions.id", ondelete="CASCADE"), nullable=False
    )

    role: Mapped["Role"] = relationship(back_populates="permissions")
    permission: Mapped["Permission"] = relationship()


class UserRole(Base):
    """
    جدول واسط کاربر <-> نقش.
    site_id اختیاری: اگر مقدار داشته باشد، این نقش فقط برای همان Site معتبر است.
    """
    __tablename__ = "user_roles"
    __table_args__ = (
        UniqueConstraint("user_id", "role_id", "site_id", name="uq_user_role_site"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), nullable=False)
    site_id: Mapped[int | None] = mapped_column(
        ForeignKey("sites.id", ondelete="CASCADE"), nullable=True
    )  # None = نقش سراسری

    user: Mapped["User"] = relationship(back_populates="roles")
    role: Mapped["Role"] = relationship()


class UserPermission(Base, TimestampMixin):
    """
    مجوز مستقیم کاربر (جدول user_permissions؛ Migration 106) — استثنای خارج از نقش‌ها.
    site_id خالی = برای همه‌ی سایت‌ها. برای یک مجوز می‌تواند چند ردیف (چند سایت) وجود داشته باشد.
    """
    __tablename__ = "user_permissions"
    __table_args__ = (UniqueConstraint("user_id", "permission_id", "site_id", name="uq_user_permission_site"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    permission_id: Mapped[int] = mapped_column(ForeignKey("permissions.id", ondelete="CASCADE"), nullable=False)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="CASCADE"), nullable=True)
    granted_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    permission: Mapped["Permission"] = relationship()
