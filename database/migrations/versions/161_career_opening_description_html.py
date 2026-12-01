"""Formatted recruitment opening descriptions."""

from alembic import op
import sqlalchemy as sa

revision = "161"
down_revision = "160"
branch_labels = depends_on = None


def upgrade():
    op.add_column("career_openings", sa.Column("description_html", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("career_openings", "description_html")
