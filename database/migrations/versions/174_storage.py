"""Private file pointers. Existing payloads are untouched by the schema upgrade."""

from alembic import op
import sqlalchemy as sa

revision = "174"
down_revision = "173"
branch_labels = depends_on = None
BLOBS = ("family_documents", "insurance_documents", "notice_attachments", "mobile_app_releases")


def upgrade():
    for table in (*BLOBS, "employees", "profile_photo_requests"):
        op.add_column(table, sa.Column("file_ref", sa.Text(), nullable=True))
    op.add_column("profile_photo_requests", sa.Column("thumb_ref", sa.Text(), nullable=True))
    for table in BLOBS:
        op.alter_column(table, "data", nullable=True)


def downgrade():
    raise RuntimeError("Restore a verified pre-storage backup instead of dropping live file references.")
