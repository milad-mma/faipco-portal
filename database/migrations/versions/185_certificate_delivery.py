"""Bind pickup notices and make certificate form submissions idempotent."""

from alembic import op

revision = "185"
down_revision = "184"
branch_labels = depends_on = None


def upgrade():
    op.execute(
        """ALTER TABLE certificate_requests
        ADD COLUMN submission_key varchar(80) UNIQUE,
        ADD COLUMN submission_digest varchar(64),
        ADD COLUMN pickup_notice_id integer REFERENCES notices(id) ON DELETE SET NULL"""
    )
    # A missing submitter is not evidence that an employee applied by proxy.
    op.execute("""UPDATE certificate_requests c
        SET info=jsonb_set(c.info,'{manual}','true'::jsonb)
        FROM users u WHERE c.state='returned' AND NOT (c.info ? 'manual')
        AND c.history->0->>'action'='submit' AND c.history->0->>'user'=u.id::text
        AND u.employee_id IS DISTINCT FROM c.employee_id
        AND NOT EXISTS (SELECT 1 FROM users owner WHERE owner.employee_id=c.employee_id)
        AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(c.history) h WHERE h->>'action'='resubmit')""")
    # Old versions inserted one personal notice and the keyed push job in
    # the same transaction. Both server timestamps default to now().
    # Refuse approximate time, text matching, ambiguous or multi-target rows.
    op.execute("""WITH candidates AS (
        SELECT c.id AS cid,n.id AS nid,h.seq,
            count(*) OVER(PARTITION BY n.id) AS owners,
            count(*) OVER(PARTITION BY c.id,h.seq) AS matches,
            row_number() OVER(PARTITION BY c.id ORDER BY h.seq DESC) AS pos,
            h.ev->>'stage' AS stage,c.state,c.commitment
        FROM certificate_requests c
        CROSS JOIN LATERAL jsonb_array_elements(c.history) WITH ORDINALITY AS h(ev,seq)
        JOIN push_dispatch_jobs j ON j.key='dispatch:certificate:'||c.id||':'||h.seq||':'||'issued'
        JOIN notices n ON n.created_at=j.created_at AND n.sender_id::text=h.ev->>'user'
        JOIN notice_targets t ON t.notice_id=n.id AND t.target_type='employee' AND t.target_id=c.employee_id
        WHERE h.ev->>'action' IN ('issue','receive') AND n.notice_type='normal'
          AND j.url='/certificates?id='||c.id AND j.notice_id IS NULL
          AND NOT EXISTS (SELECT 1 FROM notice_targets x WHERE x.notice_id=n.id AND x.id<>t.id)
    ), linked AS (
        UPDATE certificate_requests c SET pickup_notice_id=m.nid FROM candidates m
        WHERE m.cid=c.id AND m.matches=1 AND m.owners=1 AND m.pos=1
          AND m.state='issued' AND m.commitment IS DISTINCT FROM 'void' AND m.stage IS DISTINCT FROM 'issueHQ'
        RETURNING c.id
    )
    UPDATE notices n SET expire_at=now() FROM candidates m
    WHERE n.id=m.nid AND m.owners=1 AND m.matches=1
      AND (m.pos>1 OR m.stage='issueHQ' OR m.state<>'issued' OR m.commitment='void')
      AND (n.expire_at IS NULL OR n.expire_at>now())""")


def downgrade():
    op.execute(
        "ALTER TABLE certificate_requests DROP COLUMN pickup_notice_id, DROP COLUMN submission_digest, DROP COLUMN submission_key"
    )
