"""Preserve verified device evidence across late transport results."""
from alembic import op

revision = "180"
down_revision = "179"
branch_labels = depends_on = None


def upgrade():
    # A worker may have selected a pending row before the phone acknowledged
    # it. Resolve the race on the locked row without blocking a phone on HTTP.
    op.execute("""
        CREATE FUNCTION faipco_confirmed_push() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            NEW.received_at := COALESCE(NEW.received_at, NEW.opened_at);
            NEW.status := 'accepted';
            NEW.last_error := NULL;
            NEW.accepted_at := COALESCE(OLD.accepted_at, NEW.accepted_at);
            RETURN NEW;
        END $$""")
    op.execute("""
        CREATE TRIGGER protect_confirmed_push BEFORE UPDATE OF status, received_at, opened_at, last_error
        ON push_dispatch_deliveries FOR EACH ROW
        WHEN (NEW.received_at IS NOT NULL OR NEW.opened_at IS NOT NULL)
        EXECUTE FUNCTION faipco_confirmed_push()""")
    op.execute("""
        UPDATE push_dispatch_deliveries
           SET received_at=coalesce(received_at,opened_at), status='accepted', last_error=NULL
         WHERE (received_at IS NOT NULL OR opened_at IS NOT NULL)
           AND (received_at IS NULL OR status <> 'accepted' OR last_error IS NOT NULL)""")
    # Keep missing targets, pending retries and genuine failures visible.
    op.execute("""
        WITH summary AS (
          SELECT job_id, bool_and(status='accepted') AS complete,
                 count(distinct user_id) AS users, max(received_at) AS latest
          FROM push_dispatch_deliveries GROUP BY job_id
          HAVING bool_or(received_at IS NOT NULL) AND NOT bool_or(status='pending')
        ), result AS (
          SELECT j.id, s.latest, s.complete AND j.no_device_count=0
            AND s.users >= j.target_count AS ok
          FROM push_dispatch_jobs j JOIN summary s ON j.id=s.job_id
          WHERE j.status IN ('not_accepted','partial','expired','cancelled','failed')
             OR (j.status='pending' AND j.initialized AND j.no_device_count=0 AND s.users>=j.target_count)
        )
        UPDATE push_dispatch_jobs j SET status=CASE WHEN r.ok THEN 'accepted' ELSE 'partial' END,
            last_error=CASE WHEN r.ok THEN NULL ELSE 'unaccepted_targets_or_devices' END,
            finished_at=coalesce(j.finished_at,r.latest), body=NULL
        FROM result r WHERE j.id=r.id""")

def downgrade():
    op.execute("DROP TRIGGER IF EXISTS protect_confirmed_push ON push_dispatch_deliveries")
    op.execute("DROP FUNCTION IF EXISTS faipco_confirmed_push()")
    # Verified device history must survive a rollback.
