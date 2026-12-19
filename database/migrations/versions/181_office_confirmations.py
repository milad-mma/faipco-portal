"""Reconcile existing OA device evidence, without replaying business events."""
from alembic import op
import sqlalchemy as sa
from app.core.oa_receipt_v181 import confirmed_delivery

revision = "181"
down_revision = "180"
branch_labels = depends_on = None


def upgrade():
    op.add_column("oa_push_receipts", sa.Column("needs_reconcile", sa.Boolean(), nullable=False,
                                                server_default=sa.false()))
    op.create_index("ix_oa_receipts_dirty", "oa_push_receipts", ["event_id"],
                    postgresql_where=sa.text("needs_reconcile IS TRUE"))
    conn = op.get_bind()
    last = 0
    while True:
        batch = conn.execute(sa.text("""
            SELECT o.id, o.payload, o.status, r.evidence, r.latest
            FROM oa_notification_outbox o JOIN (
                SELECT event_id, max(received_at) AS latest,
                       json_agg(json_build_array(subscription_id,session_id,user_id)) AS evidence
                FROM oa_push_receipts WHERE event_id > :last
                GROUP BY event_id ORDER BY event_id LIMIT 250
            ) r ON r.event_id = o.id ORDER BY o.id FOR UPDATE OF o
        """), {"last": last}).mappings().all()
        if not batch:
            break
        updates = []
        for row in batch:
            result = confirmed_delivery(row.payload, row.status, row.evidence)
            if result:
                payload, status = result
                updates.append(dict(id=row.id, payload=payload, status=status, latest=row.latest))
        if updates:
            conn.execute(sa.text("""
                UPDATE oa_notification_outbox SET payload=:payload, status=:status,
                    last_error=CASE WHEN :status='pending' THEN last_error
                                    WHEN :status='partial' THEN 'unaccepted_targets_or_devices' ELSE NULL END,
                    sent_at=CASE WHEN :status='pending' THEN sent_at ELSE coalesce(sent_at,:latest) END
                WHERE id=:id
            """).bindparams(sa.bindparam("payload",type_=sa.JSON())), updates)
        last = batch[-1].id
    op.alter_column("oa_push_receipts", "needs_reconcile", server_default=sa.true())


def downgrade():
    op.drop_index("ix_oa_receipts_dirty",table_name="oa_push_receipts")
    op.drop_column("oa_push_receipts", "needs_reconcile")
