"""Separate policies, retain the original registration tree in place."""

from alembic import op
import sqlalchemy as sa

revision = "168"
down_revision = "167"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "insurance_contracts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("title", sa.String(150), nullable=False),
        sa.Column("config", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.execute("""INSERT INTO insurance_contracts (title, config)
        VALUES ('قرارداد اولیه بیمه ایران','{"insurer":"بیمه ایران","template":"iran","sites":[]}')""")
    table = "insurance_registrations"
    for name in (table, "insurance_registration_grants"):
        op.add_column(
            name,
            sa.Column(
                "contract_id",
                sa.Integer,
                sa.ForeignKey("insurance_contracts.id"),
                nullable=False,
                server_default="1",
            ),
        )
    op.create_unique_constraint("uq_insurance_contract_employee", table, ["contract_id", "employee_id"])
    # Replaces only the former single-column constraint, including renamed installations.
    inspector = sa.inspect(op.get_bind())
    for c in inspector.get_unique_constraints(table):
        if c["column_names"] == ["employee_id"]:
            op.drop_constraint(c["name"], table, type_="unique")
    for idx in inspector.get_indexes(table):
        if idx["unique"] and not idx.get("duplicates_constraint") and idx["column_names"] == ["employee_id"]:
            op.drop_index(idx["name"], table_name=table)
    op.create_index("ix_insurance_person_period", table, ["employee_id", "contract_id"])
    for key in ("submitted_at", "edited_at", "withdrawn_at"):
        op.add_column(table, sa.Column(key, sa.DateTime(timezone=True)))
    op.add_column(table, sa.Column("coverage_start", sa.String(10)))
    op.add_column("insurance_members", sa.Column("retired", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("insurance_registration_grants", sa.Column("revoked_at", sa.DateTime(timezone=True)))
    op.create_table(
        "insurance_activity",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("contract_id", sa.Integer, sa.ForeignKey("insurance_contracts.id"), nullable=False),
        sa.Column("employee_id", sa.Integer, sa.ForeignKey("employees.id"), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("data", sa.JSON, nullable=False),
        sa.Column("marker", sa.String(150), unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_insurance_activity_person", "insurance_activity", ["contract_id", "employee_id", "id"])
    op.create_index("ix_insurance_activity_kind", "insurance_activity", ["contract_id", "kind", "id"])


def downgrade():
    raise RuntimeError("Insurance periods contain independent histories. Restore a verified pre-upgrade backup.")
