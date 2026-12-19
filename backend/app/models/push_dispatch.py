"""Durable dispatch metadata. No endpoint URLs, credentials or receipt content."""
from datetime import datetime
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column
from app.db.session import Base


class PushDispatchJob(Base):
    __tablename__ = "push_dispatch_jobs"
    __table_args__ = (Index("ix_push_dispatch_jobs_due", "origin", "status", "next_attempt_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    origin: Mapped[str] = mapped_column(String(255), nullable=False)
    notice_id: Mapped[int | None] = mapped_column(ForeignKey("notices.id", ondelete="CASCADE"), nullable=True, index=True)
    user_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[str] = mapped_column(String(20), nullable=False)
    notice_type: Mapped[str] = mapped_column(String(30), nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    initialized: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    target_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    no_device_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(120), nullable=True)


class PushDispatchDelivery(Base):
    __tablename__ = "push_dispatch_deliveries"
    __table_args__ = (
        UniqueConstraint("job_id", "subscription_id", "session_id", name="uq_push_dispatch_job_subscription"),
        Index("ix_push_pending_session", "subscription_id", "session_id", "id", postgresql_where=text("status = 'pending'")),
        Index("ix_push_dispatch_deliveries_due", "job_id", "status", "next_attempt_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("push_dispatch_jobs.id", ondelete="CASCADE"), nullable=False)
    # Historical IDs intentionally have no FK: revoking a session must not erase delivery history.
    subscription_id: Mapped[int] = mapped_column(Integer, nullable=False)
    session_id: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(120), nullable=True)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    receipt_route: Mapped[str | None] = mapped_column(String(16))
    receipt_device: Mapped[str | None] = mapped_column(String(190))


class OfficePushReceipt(Base):
    __tablename__ = "oa_push_receipts"
    __table_args__ = (Index("ix_oa_receipts_dirty", "event_id", postgresql_where=text("needs_reconcile IS TRUE")),)
    needs_reconcile: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    event_id: Mapped[int] = mapped_column(ForeignKey("oa_notification_outbox.id", ondelete="CASCADE"), primary_key=True)
    subscription_id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int]
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    receipt_route: Mapped[str | None] = mapped_column(String(16))
    receipt_device: Mapped[str | None] = mapped_column(String(190))


class AndroidNotification(Base):
    __tablename__ = "android_notification_inbox"
    __table_args__ = (UniqueConstraint("event_key", "subscription_id", "session_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("mobile_devices.id", ondelete="CASCADE"))
    subscription_id: Mapped[int]
    session_id: Mapped[int]
    event_key: Mapped[str] = mapped_column(String(255))
    payload: Mapped[dict] = mapped_column(JSON)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvaluationAlert(Base):
    """Undelivered evaluation events only. No answers, scores or message content."""
    __tablename__ = "evaluation_alerts"
    __table_args__ = (
        UniqueConstraint("source_key", "user_id", name="uq_evaluation_alert_recipient"),
        Index("ix_evaluation_alert_account", "employee_id", "user_id"),
        Index("uq_evaluation_unclaimed", "source_key", "employee_id", unique=True,
              postgresql_where=text("user_id IS NULL"), sqlite_where=text("user_id IS NULL")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"))
    origin: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(16))
    source_key: Mapped[str] = mapped_column(String(100))
    retry_key: Mapped[str | None] = mapped_column(String(100), unique=True)
    notice_id: Mapped[int | None] = mapped_column(ForeignKey("notices.id", ondelete="CASCADE"))
    evaluation_id: Mapped[int | None] = mapped_column(ForeignKey("evaluations.id", ondelete="CASCADE"))
    period_id: Mapped[int | None] = mapped_column(ForeignKey("evaluation_periods.id", ondelete="CASCADE"))
    period_ids: Mapped[list | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
