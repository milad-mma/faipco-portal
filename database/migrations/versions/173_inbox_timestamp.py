"""Record future inbox insert times. Historical times are unknown."""
from alembic import op
import sqlalchemy as sa

revision = "173"
down_revision = "172"
branch_labels = depends_on = None


def upgrade():
    op.add_column("android_notification_inbox", sa.Column("created_at", sa.DateTime(timezone=True)))
    op.alter_column("android_notification_inbox", "created_at", server_default=sa.func.now())


def downgrade():
    op.drop_column("android_notification_inbox", "created_at")
