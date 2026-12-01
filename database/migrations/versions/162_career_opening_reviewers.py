"""Assign several recruitment reviewers to an opening."""
from alembic import op
import sqlalchemy as sa

revision = "162"
down_revision = "161"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "career_opening_reviewers",
        sa.Column("opening_id", sa.Integer(), sa.ForeignKey("career_openings.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    )
    op.create_index("ix_career_opening_reviewers_user_id", "career_opening_reviewers", ["user_id"])
    op.execute("INSERT INTO career_opening_reviewers (opening_id, user_id) SELECT id, owner_id FROM career_openings")


def downgrade():
    op.drop_table("career_opening_reviewers")
