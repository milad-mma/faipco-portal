"""Queue OA and recruitment objects after their parent rows are removed."""
from alembic import op

revision = "176"
down_revision = "175"
branch_labels = depends_on = None


def upgrade():
    op.execute(r"""
        CREATE FUNCTION release_application_files() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE name text;
        BEGIN
          FOR name IN
            SELECT OLD.details->>'_resume_file'
            UNION
            SELECT value FROM jsonb_each_text(CASE
                WHEN jsonb_typeof(OLD.details::jsonb->'_files')='object'
                THEN OLD.details::jsonb->'_files' ELSE '{}'::jsonb END)
          LOOP
            IF name ~ '^[0-9a-f]{48}[.]pdf$' THEN
              INSERT INTO storage_releases(module,ref) VALUES ('recruitment',name);
              PERFORM pg_notify('faipco_storage_release','');
            END IF;
          END LOOP;
          RETURN NULL;
        END $$""")
    op.execute("""CREATE TRIGGER release_application AFTER DELETE ON career_applications
        FOR EACH ROW EXECUTE FUNCTION release_application_files()""")
    op.execute("""CREATE FUNCTION release_oa_file() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO storage_releases(module,ref) VALUES ('automation',
                json_build_object('key','automation/'||OLD.storage_key,
                                  'size',OLD.size,'sha256',OLD.sha256)::text);
            PERFORM pg_notify('faipco_storage_release','');
            RETURN NULL;
        END $$""")
    op.execute("""CREATE TRIGGER release_oa AFTER DELETE ON oa_files
        FOR EACH ROW WHEN (OLD.storage_key IS NOT NULL)
        EXECUTE FUNCTION release_oa_file()""")


def downgrade():
    op.execute("DROP TRIGGER release_oa ON oa_files")
    op.execute("DROP TRIGGER release_application ON career_applications")
    op.execute("DROP FUNCTION release_oa_file()")
    op.execute("DROP FUNCTION release_application_files()")
