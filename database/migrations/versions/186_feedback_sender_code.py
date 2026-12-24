"""Snapshot the sender's synced personnel code, using the current link for older messages."""
from alembic import op
import sqlalchemy as sa

revision = "186"
down_revision = "185"
branch_labels = depends_on = None


def upgrade():
    op.add_column("feedback_messages", sa.Column("sender_personnel_code", sa.String(64), nullable=True))
    op.execute("""
        UPDATE feedback_messages AS f
        SET sender_personnel_code = e.personnel_code
        FROM users AS u JOIN employees AS e ON e.id = u.employee_id
        WHERE f.sender_id = u.id AND e.is_manually_created IS FALSE
          AND f.sender_personnel_code IS NULL
    """)


def downgrade():
    op.drop_column("feedback_messages", "sender_personnel_code")
