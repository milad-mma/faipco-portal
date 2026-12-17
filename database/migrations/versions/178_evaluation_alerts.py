"""Outstanding evaluation notifications independent of transport retention."""
from alembic import op
import sqlalchemy as sa

revision = "178"
down_revision = "177"
branch_labels = depends_on = None
depends_on = None


def upgrade():
    op.create_table("evaluation_alerts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("employee_id", sa.Integer, sa.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
        sa.Column("origin", sa.String(255), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("source_key", sa.String(100), nullable=False),
        sa.Column("retry_key", sa.String(100), unique=True),
        sa.Column("notice_id", sa.Integer, sa.ForeignKey("notices.id", ondelete="CASCADE")),
        sa.Column("evaluation_id", sa.Integer, sa.ForeignKey("evaluations.id", ondelete="CASCADE")),
        sa.Column("period_id", sa.Integer, sa.ForeignKey("evaluation_periods.id", ondelete="CASCADE")),
        sa.Column("period_ids", sa.JSON),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("source_key", "user_id", name="uq_evaluation_alert_recipient"))
    op.create_index("ix_evaluation_alert_account", "evaluation_alerts", ["employee_id", "user_id"])
    op.create_index("uq_evaluation_unclaimed", "evaluation_alerts", ["source_key", "employee_id"],
                    unique=True, postgresql_where=sa.text("user_id IS NULL"))


def downgrade():
    op.drop_table("evaluation_alerts")
