"""Reserve negative portal references for records without a KaraWeb request."""

from alembic import op
import sqlalchemy as sa

revision = "191"
down_revision = "190"
branch_labels = depends_on = None


def upgrade():
    op.execute("CREATE SEQUENCE leave_external_ref AS integer INCREMENT BY -1 START WITH -1 MAXVALUE -1 NO CYCLE")
    op.create_index(
        "ix_leave_external_owner",
        "leave_receipts",
        ["site_id", "employee_id"],
        postgresql_where=sa.text("request_id < 0"),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM leave_receipts WHERE request_id < 0")):
        raise RuntimeError("Preserve external attendance history before rollback")
    op.drop_index("ix_leave_external_owner", table_name="leave_receipts")
    op.execute("DROP SEQUENCE leave_external_ref")
