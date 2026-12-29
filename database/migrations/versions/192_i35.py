"""Financial evidence independent of employee-facing receipt data. No backfill."""

from alembic import op
import sqlalchemy as sa

revision = "192_i35"
down_revision = "188"
branch_labels = depends_on = None


def upgrade():
    op.add_column("loan_installments", sa.Column("manual_override", sa.Boolean()))
    for k, t in [
        ("loan_site", sa.Integer()),
        ("loan_month", sa.String(7)),
        ("loan_data", sa.Text()),
        ("loan_result", sa.String(24)),
    ]:
        op.add_column("payroll_receipts", sa.Column(k, t))
    op.create_index("ix_payroll_receipts_loan_site", "payroll_receipts", ["loan_site"])
    op.create_table(
        "payroll_matches",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("receipt_id", sa.Integer, sa.ForeignKey("payroll_receipts.id"), nullable=False, index=True),
        sa.Column("request_id", sa.Integer, sa.ForeignKey("loan_requests.id"), nullable=False),
        sa.Column("installment_id", sa.Integer, sa.ForeignKey("loan_installments.id"), nullable=False),
        sa.Column("month", sa.String(7), nullable=False),
        sa.Column("row_no", sa.Integer, nullable=False),
        sa.Column("amount", sa.BigInteger, nullable=False),
        sa.Column("balance", sa.BigInteger, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_id", sa.Integer, nullable=False),
        sa.Column("reversed_at", sa.DateTime(timezone=True)),
        sa.Column("reversed_by", sa.Integer),
        sa.Column("manual", sa.Boolean, nullable=False),
        sa.UniqueConstraint("receipt_id", "row_no", name="uq_payroll_row"),
    )
    for name, cols in [("month", ["request_id", "month"]), ("inst", ["installment_id"])]:
        op.create_index(
            "uq_payroll_" + name,
            "payroll_matches",
            cols,
            unique=True,
            postgresql_where=sa.text("reversed_at IS NULL"),
        )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT 1 FROM payroll_matches)")):
        raise RuntimeError("Preserve financial history. Use the documented application rollback.")
    op.drop_table("payroll_matches")
    op.drop_column("loan_installments", "manual_override")
    for k in ("loan_site", "loan_month", "loan_data", "loan_result"):
        op.drop_column("payroll_receipts", k)
