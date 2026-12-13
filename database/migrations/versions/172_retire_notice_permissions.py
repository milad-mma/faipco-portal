"""Retire two unused grants while preserving historical role targets."""
from alembic import op

revision = "172"
down_revision = "171"
branch_labels = depends_on = None


def upgrade():
    # The two grant tables cascade on permission deletion. No notice, audience,
    # role membership or delivery record is linked to these permission IDs.
    op.execute("""
        DELETE FROM permissions
        WHERE code IN ('notices.create', 'notices.target.role')
    """)


def downgrade():
    # Data cleanup only. 171 does not require either permission. Do not
    # recreate obsolete codes or guess which users used to hold them.
    pass
