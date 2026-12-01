"""Versioned recruitment forms, site openings and shared general inbox."""

from alembic import op
import sqlalchemy as sa

revision = "160"
down_revision = "159"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "career_forms",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "author_id", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("draft", sa.JSON, nullable=False),
        sa.Column("published", sa.JSON),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("edit_version", sa.Integer, nullable=False),
    )
    op.create_table(
        "career_openings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "site_id", sa.Integer, sa.ForeignKey("sites.id"), nullable=False, index=True
        ),
        sa.Column(
            "owner_id",
            sa.Integer,
            sa.ForeignKey("users.id"),
            nullable=False,
            index=True,
        ),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("description", sa.Text, nullable=False),
        sa.Column("starts", sa.String(10), nullable=False),
        sa.Column("ends", sa.String(10), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("forms", sa.JSON, nullable=False),
        sa.Column("edit_version", sa.Integer, nullable=False),
    )
    op.add_column("career_page_settings", sa.Column("general_forms", sa.JSON))
    op.add_column(
        "career_applications",
        sa.Column("opening_id", sa.Integer, sa.ForeignKey("career_openings.id")),
    )
    op.create_index(
        "ix_career_applications_opening_id", "career_applications", ["opening_id"]
    )
    op.add_column(
        "career_applications",
        sa.Column(
            "claimed_by", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
    )


def downgrade():
    for name in ("claimed_by", "opening_id"):
        op.drop_column("career_applications", name)
    op.drop_column("career_page_settings", "general_forms")
    op.drop_table("career_openings")
    op.drop_table("career_forms")
