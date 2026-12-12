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
        SELECT 'قرارداد اولیه بیمه ایران','{"insurer":"بیمه ایران","template":"iran","sites":[]}'
        WHERE EXISTS (SELECT 1 FROM insurance_registrations)
           OR EXISTS (SELECT 1 FROM insurance_registration_grants)""")
    # ID 1 is reserved for pre-period records even on an empty database.
    op.execute("SELECT setval(pg_get_serial_sequence('insurance_contracts', 'id'), 1, true)")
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
    """Reverse the schema only when every stored value is representable on 167."""
    # Keep the preflight and DDL in the same PostgreSQL transaction. A concurrent
    # enrollment must not slip between validation and removing policy columns.
    op.execute("""
        LOCK TABLE insurance_contracts, insurance_registrations, insurance_members,
                   insurance_registration_grants, insurance_activity
        IN ACCESS EXCLUSIVE MODE
    """)
    incompatible = op.get_bind().execute(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM insurance_contracts
            WHERE id <> 1 OR title <> 'قرارداد اولیه بیمه ایران'
               OR config::jsonb <> jsonb_build_object(
                   'insurer', 'بیمه ایران', 'template', 'iran', 'sites', '[]'::jsonb)
        ) OR EXISTS (SELECT 1 FROM insurance_activity)
          OR EXISTS (
              SELECT 1 FROM insurance_registrations
              WHERE contract_id <> 1 OR submitted_at IS NOT NULL OR edited_at IS NOT NULL
                 OR withdrawn_at IS NOT NULL OR coverage_start IS NOT NULL
          ) OR EXISTS (SELECT 1 FROM insurance_members WHERE retired)
          OR EXISTS (
              SELECT 1 FROM insurance_registration_grants
              WHERE contract_id <> 1 OR revoked_at IS NOT NULL
          )
    """)).scalar_one()
    if incompatible:
        raise RuntimeError(
            "Cannot revert 168: insurance history or policy data would be lost. "
            "Keep revision 168 and preserve all records."
        )

    table = "insurance_registrations"
    op.create_unique_constraint("insurance_registrations_employee_id_key", table, ["employee_id"])
    op.drop_table("insurance_activity")
    op.drop_column("insurance_registration_grants", "revoked_at")
    op.drop_column("insurance_members", "retired")
    for key in ("coverage_start", "withdrawn_at", "edited_at", "submitted_at"):
        op.drop_column(table, key)
    op.drop_index("ix_insurance_person_period", table_name=table)
    op.drop_constraint("uq_insurance_contract_employee", table, type_="unique")
    op.drop_column("insurance_registration_grants", "contract_id")
    op.drop_column(table, "contract_id")
    op.drop_table("insurance_contracts")
