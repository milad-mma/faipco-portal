"""One active SMS login challenge per employee, including first-time users."""
from alembic import op
import sqlalchemy as sa

revision = "164"
down_revision = "163"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "mobile_login_codes",
        sa.Column("employee_id", sa.Integer, sa.ForeignKey("employees.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts_left", sa.Integer, nullable=False),
    )


def downgrade():
    op.drop_table("mobile_login_codes")
