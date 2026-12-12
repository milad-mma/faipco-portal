"""Store only merged, verified work connectivity in existing presence sessions."""
from alembic import op
import sqlalchemy as sa

revision = "166"
down_revision = "165"
branch_labels = depends_on = None


def upgrade():
    op.add_column("presence_sessions", sa.Column("work_shift_day", sa.Date()))
    op.add_column("presence_sessions", sa.Column("work_shift_end", sa.DateTime(timezone=True)))
    op.create_index("ix_work_network_day", "presence_sessions", ["work_shift_day", "employee_id"],
                    postgresql_where=sa.text("kind = 'work_net'"))


def downgrade():
    op.drop_index("ix_work_network_day", table_name="presence_sessions")
    op.drop_column("presence_sessions", "work_shift_end")
    op.drop_column("presence_sessions", "work_shift_day")
