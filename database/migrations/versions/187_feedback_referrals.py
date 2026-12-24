"""One active feedback referral, with a private append-only application history."""
from alembic import op
import sqlalchemy as sa

revision = "187"
down_revision = "186"
branch_labels = depends_on = None


def upgrade():
    for name in ("referral_user_id", "referral_employee_id", "referral_site_id"):
        op.add_column("feedback_messages", sa.Column(name, sa.Integer(), nullable=True))
    op.add_column("feedback_messages", sa.Column("referral_log", sa.JSON(), nullable=True))
    op.create_index("ix_feedback_referral_user", "feedback_messages", ["referral_user_id"])


def downgrade():
    op.drop_index("ix_feedback_referral_user", table_name="feedback_messages")
    for name in ("referral_log", "referral_site_id", "referral_employee_id", "referral_user_id"):
        op.drop_column("feedback_messages", name)
