"""Preserve exact amounts on finance events without changing existing requests."""
from alembic import op
import sqlalchemy as sa

revision = "167"
down_revision = "166"
branch_labels = depends_on = None


def upgrade():
    op.add_column("advance_request_events", sa.Column("previous_amount", sa.BigInteger()))
    op.add_column("advance_request_events", sa.Column("new_amount", sa.BigInteger()))


def downgrade():
    op.drop_column("advance_request_events", "new_amount")
    op.drop_column("advance_request_events", "previous_amount")
