"""add section_parent_column - escalate to parent section when self-managed

Revision ID: 063
Revises: 062
Create Date: 2026-09-17

اگر درخواست‌دهنده مدیر واحد خودش است، ستون TFather مسیر رسیدن به مدیر بالادستی را مشخص می‌کند. فرد نمی‌تواند تأییدکنندهٔ درخواست خودش باشد.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "063"
down_revision: Union[str, None] = "062"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "leave_request_mappings",
        sa.Column("section_parent_column", sa.String(length=128), nullable=True, server_default="TFather"),
    )


def downgrade() -> None:
    op.drop_column("leave_request_mappings", "section_parent_column")
