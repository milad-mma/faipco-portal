"""Portal origin and cancellation journal. Never backfill from date matches."""

from alembic import op
import sqlalchemy as sa

revision = "189"
down_revision = "188"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "leave_receipts",
        sa.Column("site_id", sa.Integer, sa.ForeignKey("sites.id"), primary_key=True),
        sa.Column("request_id", sa.Integer, primary_key=True),
        sa.Column("employee_id", sa.Integer, sa.ForeignKey("employees.id"), nullable=False, index=True),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("stamp", sa.String(64), nullable=False),
        sa.Column("effect", sa.JSON, nullable=False),
        sa.Column("history", sa.JSON, nullable=False),
        sa.Column("reviewer_id", sa.Integer, sa.ForeignKey("employees.id"), index=True),
        *(
            sa.Column(k, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())
            for k in ("created_at", "updated_at")
        )
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM leave_receipts")):
        raise RuntimeError("Preserve leave receipts and audit history before rollback")
    op.drop_table("leave_receipts")
