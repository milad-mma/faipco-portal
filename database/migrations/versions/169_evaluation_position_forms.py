"""Reusable evaluation form choices and a fixed roster for new periods."""
import sqlalchemy as sa
from alembic import op

revision = "169"
down_revision = "168"
branch_labels = depends_on = None


def upgrade():
    op.add_column("employees", sa.Column("position_code", sa.Text()))
    op.add_column("evaluation_periods", sa.Column("fixed_roster", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "evaluation_form_rules",
        sa.Column("site_id", sa.Integer, sa.ForeignKey("sites.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("key", sa.Text, primary_key=True),
        sa.Column("label", sa.Text, nullable=False),
        sa.Column("form_id", sa.Integer, sa.ForeignKey("evaluation_forms.id", ondelete="RESTRICT"), nullable=False),
    )
    op.create_table(
        "evaluation_period_members",
        sa.Column("period_id", sa.Integer, sa.ForeignKey("evaluation_periods.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("employee_id", sa.Integer, sa.ForeignKey("employees.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("form_id", sa.Integer, sa.ForeignKey("evaluation_forms.id", ondelete="RESTRICT"), nullable=False),
    )


def downgrade():
    op.execute("LOCK TABLE evaluation_form_rules, evaluation_periods, evaluation_period_members IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT 1 FROM evaluation_form_rules) OR "
                                    "EXISTS(SELECT 1 FROM evaluation_periods WHERE fixed_roster)")):
        raise RuntimeError("Cannot revert 169 while evaluation mappings or fixed periods exist")
    op.drop_table("evaluation_period_members")
    op.drop_table("evaluation_form_rules")
    op.drop_column("evaluation_periods", "fixed_roster")
    op.drop_column("employees", "position_code")
