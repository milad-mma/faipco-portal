"""Preserve the first confirmed delivery path independently of inbox retention."""
from alembic import op
import sqlalchemy as sa

revision = "179"
down_revision = "178"
branch_labels = depends_on = None

TABLES = ("push_dispatch_deliveries", "oa_push_receipts")


def upgrade():
    for table in TABLES:
        op.add_column(table, sa.Column("receipt_route", sa.String(16), nullable=True))
        op.add_column(table, sa.Column("receipt_device", sa.String(190), nullable=True))


def downgrade():
    for table in TABLES:
        op.drop_column(table, "receipt_device")
        op.drop_column(table, "receipt_route")
