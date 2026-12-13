"""Publish a start notice once for new evaluation periods and upcoming periods."""
import sqlalchemy as sa
from alembic import op

revision = "170"
down_revision = "169"
branch_labels = depends_on = None


def upgrade():
    op.add_column("evaluation_periods", sa.Column("start_notice_pending", sa.Boolean(),
                                                nullable=False, server_default=sa.true()))
    # No surprise notifications for previously started or historical periods.
    op.execute("""UPDATE evaluation_periods SET start_notice_pending = false
                  WHERE status IN ('closed', 'archived') OR
                  (status = 'active' AND start_date <= now()) OR end_date <= now()""")
    op.create_index("ix_evaluation_start_pending", "evaluation_periods", ["start_date"],
                    postgresql_where=sa.text("start_notice_pending IS TRUE"))


def downgrade():
    op.drop_index("ix_evaluation_start_pending", table_name="evaluation_periods")
    op.drop_column("evaluation_periods", "start_notice_pending")
