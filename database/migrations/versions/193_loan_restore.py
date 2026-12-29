"""Preserve prior decisions, allowing a superseded row to be matched again."""

from alembic import op
import sqlalchemy as sa

revision = "193_loan_restore"
down_revision = "192_i35"
branch_labels = depends_on = None


def upgrade():
    op.add_column("payroll_matches", sa.Column("prior_decision", sa.Text()))
    op.create_index(
        "uq_payroll_live_row",
        "payroll_matches",
        ["receipt_id", "row_no"],
        unique=True,
        postgresql_where=sa.text("reversed_at IS NULL"),
    )
    op.drop_constraint("uq_payroll_row", "payroll_matches", type_="unique")


def downgrade():
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM payroll_matches WHERE prior_decision IS NOT NULL)")
    ):
        raise RuntimeError("Preserve replacement and manual decision history")
    op.create_unique_constraint("uq_payroll_row", "payroll_matches", ["receipt_id", "row_no"])
    op.drop_index("uq_payroll_live_row", table_name="payroll_matches")
    op.drop_column("payroll_matches", "prior_decision")
