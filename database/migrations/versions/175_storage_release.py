"""Queue only references actually removed by committed transactions."""
from alembic import op

revision = "175"
down_revision = "174"
branch_labels = depends_on = None

SOURCES = (
    ("employees", "file_ref", "employees"),
    ("profile_photo_requests", "file_ref", "employees"),
    ("profile_photo_requests", "thumb_ref", "employees"),
    ("family_documents", "file_ref", "family"),
    ("insurance_documents", "file_ref", "insurance"),
    ("notice_attachments", "file_ref", "notices"),
    ("mobile_app_releases", "file_ref", "android"),
    ("system_settings", "value", "branding"),
)


def upgrade():
    op.execute("""CREATE TABLE storage_releases (
        id bigserial PRIMARY KEY, module text NOT NULL, ref text NOT NULL,
        retry_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("""CREATE FUNCTION enqueue_storage_release() RETURNS trigger
    LANGUAGE plpgsql AS $$
    DECLARE prior text;
    BEGIN
        IF TG_ARGV[0] = 'branding' THEN
            IF OLD.key !~ '^(storage[.]copy[.])?(login_background|app_logo|app_logo_small|pwa_icon|favicon|surface_logo_[a-zA-Z0-9_]+)_data$' THEN
                RETURN NULL;
            END IF;
            prior := OLD.value;
        ELSIF TG_ARGV[1] = 'thumb_ref' THEN
            prior := OLD.thumb_ref;
        ELSE
            prior := OLD.file_ref;
        END IF;
        IF left(prior,1) = '{' THEN
            INSERT INTO storage_releases(module,ref) VALUES (TG_ARGV[0], prior);
            PERFORM pg_notify('faipco_storage_release','');
        END IF;
        RETURN NULL;
    END $$""")
    for table, col, module in SOURCES:
        for action, condition in [
            ("DELETE", f"OLD.{col} IS NOT NULL"),
            ("UPDATE OF " + col, f"OLD.{col} IS NOT NULL AND OLD.{col} IS DISTINCT FROM NEW.{col}"),
        ]:
            event = action.split()[0].lower()
            op.execute(f"""CREATE TRIGGER release_{col}_{event} AFTER {action} ON {table}
                FOR EACH ROW WHEN ({condition})
                EXECUTE FUNCTION enqueue_storage_release('{module}', '{col}')""")


def downgrade():
    for table, col, _ in SOURCES:
        for event in ("delete", "update"):
            op.execute(f"DROP TRIGGER release_{col}_{event} ON {table}")
    op.execute("DROP FUNCTION enqueue_storage_release()")
    op.execute("DROP TABLE storage_releases")
