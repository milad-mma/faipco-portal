"""
جدول‌های ماژول «بیمه تکمیلی»:
- InsuranceRegistration: یک ثبت‌نام برای هر پرسنل (اطلاعات شخص اصلی + بانکی)
- InsuranceMember: اعضای خانواده یک ثبت‌نام (همسر/فرزند/پدر/مادر)
- InsuranceDocument: مدرک کفالت/حضانت یک عضو (محتوای فایل داخل دیتابیس)
مقادیر ثابت بیمه‌گر ذخیره نمی‌شوند و هنگام خروجی Excel اضافه می‌شوند.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Index,
    UniqueConstraint,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.models.base import TimestampMixin


class InsuranceRegistration(Base, TimestampMixin):
    __tablename__ = "insurance_registrations"
    __table_args__ = (
        UniqueConstraint("contract_id", "employee_id", name="uq_insurance_contract_employee"),
        Index("ix_insurance_person_period", "employee_id", "contract_id"),
    )
    contract_id: Mapped[int] = mapped_column(ForeignKey("insurance_contracts.id"), server_default="1")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    coverage_start: Mapped[str | None] = mapped_column(String(10))

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), nullable=False)
    # نسخه‌ای از اطلاعات پرسنل در لحظه ثبت (تا خروجی Excel با تغییرات بعدی Sync عوض نشود)
    personnel_code: Mapped[str] = mapped_column(String(64), nullable=False)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    father_name: Mapped[str] = mapped_column(String(100), nullable=False)
    birth_date: Mapped[str] = mapped_column(String(10), nullable=False)
    gender: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    marital_status: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    national_id: Mapped[str] = mapped_column(String(10), nullable=False)
    birth_certificate_no: Mapped[str] = mapped_column(String(20), nullable=False)
    mobile_number: Mapped[str] = mapped_column(String(11), nullable=False)
    employment_date: Mapped[str] = mapped_column(String(10), nullable=False)
    insurance_no: Mapped[str] = mapped_column(String(10), nullable=False)
    bank_code: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    account_number: Mapped[str] = mapped_column(String(40), nullable=False)
    sheba: Mapped[str] = mapped_column(String(24), nullable=False)
    account_type: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    account_owner: Mapped[str] = mapped_column(String(200), nullable=False)
    account_owner_national_id: Mapped[str] = mapped_column(String(10), nullable=False)
    # ترک کار (Migration 116): ثبت‌نام حذف نمی‌شود؛ هشدار برای مسئول بیمه = پرسنل غیرفعال و left_reviewed_at خالی.
    # employee_left_at زمانی است که Sync پرسنل را غیرفعال کرد (برای ترک‌کرده‌های قبل از این نسخه خالی است).
    employee_left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    left_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    left_reviewed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    employee = relationship("Employee")
    members: Mapped[list["InsuranceMember"]] = relationship(
        primaryjoin="and_(InsuranceRegistration.id == InsuranceMember.registration_id, InsuranceMember.retired == False)",
        back_populates="registration",
        cascade="all, delete-orphan",
        order_by="InsuranceMember.sort_order",
    )


class InsuranceMember(Base):
    """یک عضو خانواده؛ member_type='pending' یعنی نگهدارنده موقت مدرکی که هنوز به عضو واقعی وصل نشده."""

    __tablename__ = "insurance_members"
    retired: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)

    id: Mapped[int] = mapped_column(primary_key=True)
    registration_id: Mapped[int] = mapped_column(
        ForeignKey("insurance_registrations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    member_type: Mapped[str] = mapped_column(String(16), nullable=False)
    relation_code: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    dependency_code: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    father_name: Mapped[str] = mapped_column(String(100), nullable=False)
    birth_date: Mapped[str] = mapped_column(String(10), nullable=False)
    gender: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    marital_status: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    national_id: Mapped[str] = mapped_column(String(10), nullable=False)
    birth_certificate_no: Mapped[str] = mapped_column(String(20), nullable=False)
    mobile_number: Mapped[str] = mapped_column(String(11), nullable=False)
    kafala_status: Mapped[str | None] = mapped_column(String(3), nullable=True)  # yes / no / NULL (پرسیده نشده)
    # زمانی که مدیر مدرک کفالت این عضو را رد و حذف کرد (NULL = رد نشده)؛ با ثبت دوباره‌ی فرم پاک می‌شود
    document_rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    registration: Mapped[InsuranceRegistration] = relationship(back_populates="members")
    document: Mapped["InsuranceDocument | None"] = relationship(
        back_populates="member", cascade="all, delete-orphan", uselist=False
    )


class InsuranceDocument(Base):
    """فایل مدرک یک عضو؛ هر عضو حداکثر یک مدرک دارد."""

    __tablename__ = "insurance_documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(
        ForeignKey("insurance_members.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    # deferred: محتوای فایل با select/selectinload بارگذاری نمی‌شود؛ برای خواندن باید undefer(InsuranceDocument.data) شود
    file_ref: Mapped[str | None] = mapped_column(nullable=True)
    data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    member: Mapped[InsuranceMember] = relationship(back_populates="document")


class InsuranceSiteSetting(Base, TimestampMixin):
    """
    فعال/غیرفعال بودن ثبت‌نام بیمه تکمیلی برای یک سایت (Migration 100). نبودِ ردیف = فعال.
    فقط ثبت/ویرایش پرسنل همان سایت را می‌بندد؛ پنل مدیریت و پرونده‌های موجود دست نمی‌خورند.
    """

    __tablename__ = "insurance_site_settings"

    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id", ondelete="CASCADE"), primary_key=True)
    is_disabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class InsuranceRegistrationGrant(Base, TimestampMixin):
    """
    ثبت‌نام اختصاصی (Migration 116): ثبت‌نام/ویرایش برای این پرسنل از starts_at تا ends_at باز است، حتی اگر ثبت‌نام
    سایتش بسته باشد. هر پرسنل می‌تواند چند بازه داشته باشد؛ بازه‌ای که «الان» داخلش باشد ملاک است.
    """

    __tablename__ = "insurance_registration_grants"
    contract_id: Mapped[int] = mapped_column(ForeignKey("insurance_contracts.id"), server_default="1")
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    employee = relationship("Employee")


class InsuranceContract(Base):
    __tablename__ = "insurance_contracts"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(150))
    config: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class InsuranceActivity(Base):
    __tablename__ = "insurance_activity"
    __table_args__ = (
        Index("ix_insurance_activity_person", "contract_id", "employee_id", "id"),
        Index("ix_insurance_activity_kind", "contract_id", "kind", "id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("insurance_contracts.id"))
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    kind: Mapped[str] = mapped_column(String(30))
    state: Mapped[str] = mapped_column(String(24))
    data: Mapped[dict] = mapped_column(JSON)
    marker: Mapped[str | None] = mapped_column(String(150), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
