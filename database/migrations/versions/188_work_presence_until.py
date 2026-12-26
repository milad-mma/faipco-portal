"""Separate attendance authorization from scheduled shift end."""
from alembic import op
import sqlalchemy as sa

revision = "188"
down_revision = "187"
branch_labels = depends_on = None


def upgrade():
    op.add_column("presence_sessions", sa.Column("work_presence_until", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("presence_sessions", "work_presence_until")
