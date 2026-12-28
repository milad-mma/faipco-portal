"""Preserve administrative decisions without altering the cancellation history."""

from alembic import op
import sqlalchemy as sa

revision = "190"
down_revision = "189"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "leave_admin_changes",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("site_id", sa.Integer, sa.ForeignKey("sites.id"), index=True, nullable=False),
        sa.Column("request_id", sa.Integer, index=True, nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("details", sa.JSON, nullable=False),
        *(
            sa.Column(k, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())
            for k in ("created_at", "updated_at")
        )
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM leave_admin_changes")):
        raise RuntimeError("Preserve administrative history before rollback")
    op.drop_table("leave_admin_changes")
