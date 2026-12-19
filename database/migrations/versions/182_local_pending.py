"""Small index for the authenticated pending browser inbox. No payload copies."""
from alembic import op
import sqlalchemy as sa

revision = "182"
down_revision = "181"
branch_labels = depends_on = None


def upgrade():
    op.create_index("ix_push_pending_session", "push_dispatch_deliveries",
                    ["subscription_id", "session_id", "id"], postgresql_where=sa.text("status = 'pending'"))


def downgrade():
    op.drop_index("ix_push_pending_session", table_name="push_dispatch_deliveries")
