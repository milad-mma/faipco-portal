from datetime import datetime
from sqlalchemy import ForeignKey, String, DateTime, func, Integer
from sqlalchemy.dialects.postgresql import JSONB, ARRAY
from sqlalchemy.orm import Mapped, mapped_column
from app.db.session import Base


class Policy(Base):
    __tablename__ = "certificate_settings"
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), primary_key=True)
    policy: Mapped[dict] = mapped_column(JSONB)


class Certificate(Base):
    __tablename__ = "certificate_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"))
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    info: Mapped[dict] = mapped_column(JSONB)
    route: Mapped[list] = mapped_column(JSONB)
    actors: Mapped[list] = mapped_column(ARRAY(Integer))
    history: Mapped[list] = mapped_column(JSONB)
    state: Mapped[str] = mapped_column(String(20))
    serial_no: Mapped[str | None] = mapped_column(String(80))
    commitment: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    submission_key: Mapped[str | None] = mapped_column(String(80), unique=True)
    submission_digest: Mapped[str | None] = mapped_column(String(64))
    pickup_notice_id: Mapped[int | None] = mapped_column(
        ForeignKey("notices.id", ondelete="SET NULL")
    )
