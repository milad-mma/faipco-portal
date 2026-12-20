"""Opt-in public verification key on the existing installation. No session rewrite."""
from alembic import op
import sqlalchemy as sa

revision = "183"
down_revision = "182"
branch_labels = depends_on = None


def upgrade():
    op.add_column("mobile_devices", sa.Column("recovery_key", sa.String(160), nullable=True))


def downgrade():
    op.drop_column("mobile_devices", "recovery_key")
