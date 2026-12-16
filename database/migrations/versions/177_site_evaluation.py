"""Site-specific exemptions and immutable evaluation ownership."""
from alembic import op
import sqlalchemy as sa

revision = "177"
down_revision = "176"
branch_labels = depends_on = None
depends_on = None
TABLE = "evaluation_exemptions"


def upgrade():
    for constraint in sa.inspect(op.get_bind()).get_unique_constraints(TABLE):
        if constraint["column_names"] == ["employee_id"]:
            op.drop_constraint(constraint["name"], TABLE, type_="unique")
    op.create_unique_constraint("uq_exempt_site_person", TABLE, ["site_id", "employee_id"])
    op.add_column("evaluation_period_members", sa.Column(
        "owner_site_id", sa.Integer, sa.ForeignKey("sites.id", ondelete="RESTRICT"), nullable=True))
    # Historical single-site periods were local. Keep global legacy attribution unchanged.
    op.execute("""UPDATE evaluation_period_members m SET owner_site_id=p.site_id
                  FROM evaluation_periods p WHERE p.id=m.period_id AND p.site_id IS NOT NULL""")


def downgrade():
    if op.get_bind().scalar(sa.text(
            "SELECT EXISTS(SELECT employee_id FROM evaluation_exemptions GROUP BY employee_id HAVING count(*)>1)")):
        raise RuntimeError("Multiple site exemptions would be lost. Restore a matching backup instead.")
    op.create_unique_constraint("uq_exempt_employee", TABLE, ["employee_id"])
    op.drop_constraint("uq_exempt_site_person", TABLE, type_="unique")
    op.drop_column("evaluation_period_members", "owner_site_id")
