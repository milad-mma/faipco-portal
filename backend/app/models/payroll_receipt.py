"""
مدل PayrollReceipt: فیش حقوقی ذخیره‌شده‌ی یک پرسنل برای یک اطلاعیه از نوع «فیش حقوقی».

به‌ازای هر پرسنلی که کدش (Code) در فایل آپلودشده پیدا شود یک رکورد ساخته می‌شود.
دسترسی: رکورد همیشه با (notice_id, employee_id == current_user.employee_id) واکشی می‌شود
تا هیچ پرسنلی نتواند فیش پرسنل دیگر را لیست کند یا بخواند.
fields_json به‌صورت عمومی (Generic) ذخیره می‌شود، نه ستون‌های ثابت مثل «حقوق پایه»،
تا با هر ساختار فایل ورودی سازگار باشد؛ هر فیلد فقط یک ردیف {label, value} است.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class PayrollReceipt(Base):
    """
    یک فیش حقوقی: اتصال یک اطلاعیه به یک پرسنل همراه با فیلدهای خام فیش.
    برای هر (notice_id, employee_id) فقط یک رکورد مجاز است.
    """

    __tablename__ = "payroll_receipts"
    __table_args__ = (
        UniqueConstraint(
            "notice_id", "employee_id", name="uq_payroll_receipt_notice_employee"
        ),  # هر پرسنل در هر اطلاعیه یک فیش
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    notice_id: Mapped[int] = mapped_column(
        ForeignKey("notices.id", ondelete="CASCADE"), nullable=False
    )  # با حذف اطلاعیه فیش‌ها هم حذف می‌شوند
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # کد پرسنلی در لحظه‌ی آپلود (Snapshot، مستقل از تغییرات بعدی personnel_code خودِ پرسنل)
    source_personnel_code: Mapped[str] = mapped_column(String(64), nullable=False)

    # JSON از لیست [{"label": "...", "value": "...", "section": "..."}] — فیلدهای خام فیش
    # با همان ترتیب فایل اصلی، بدون هیچ فرض ساختاری فراتر از وجود Code.
    fields_json: Mapped[str] = mapped_column(Text, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    employee: Mapped["Employee"] = relationship()  # noqa: F821

    loan_site: Mapped[int | None] = mapped_column(index=True)
    loan_month: Mapped[str | None] = mapped_column(String(7))
    loan_data: Mapped[str | None] = mapped_column(Text)
    loan_result: Mapped[str | None] = mapped_column(String(24))


from sqlalchemy import BigInteger, Index, text


class PayrollMatch(Base):
    __tablename__ = "payroll_matches"
    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("payroll_receipts.id"), index=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("loan_requests.id"))
    installment_id: Mapped[int] = mapped_column(ForeignKey("loan_installments.id"))
    month: Mapped[str] = mapped_column(String(7))
    row_no: Mapped[int]
    amount: Mapped[int] = mapped_column(BigInteger)
    balance: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor_id: Mapped[int]
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reversed_by: Mapped[int | None]
    manual: Mapped[bool] = mapped_column(default=False)
    prior_decision: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        Index(
            "uq_payroll_live_row", "receipt_id", "row_no", unique=True, postgresql_where=text("reversed_at IS NULL")
        ),
        Index("uq_payroll_month", "request_id", "month", unique=True, postgresql_where=text("reversed_at IS NULL")),
        Index("uq_payroll_inst", "installment_id", unique=True, postgresql_where=text("reversed_at IS NULL")),
    )
