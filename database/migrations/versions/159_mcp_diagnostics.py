"""Short-lived, session-bound diagnostic OAuth grants."""
from alembic import op
import sqlalchemy as sa

revision = "159"
down_revision = "158"
branch_labels = depends_on = None


def upgrade():
    op.create_table("mcp_diagnostic_grants",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sid", sa.String(36), nullable=False),
        sa.Column("binding", sa.String(64), nullable=False),
        sa.Column("challenge", sa.String(43)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_mcp_grants_expiry", "mcp_diagnostic_grants", ["expires_at"])


def downgrade():
    op.drop_table("mcp_diagnostic_grants")
