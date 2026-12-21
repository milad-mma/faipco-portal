"""Family identity and manual personnel certificates."""

from alembic import op

revision = "184"
down_revision = "183"
branch_labels = depends_on = None


def upgrade():
    for sql in [
        "ALTER TABLE family_profiles ADD COLUMN employee_father_name varchar(100)",
        "CREATE TABLE certificate_settings(site_id integer PRIMARY KEY REFERENCES sites(id), policy jsonb NOT NULL)",
        """CREATE TABLE certificate_requests(
        id serial PRIMARY KEY, site_id integer NOT NULL REFERENCES sites(id),
        employee_id integer NOT NULL REFERENCES employees(id),
        info jsonb NOT NULL, route jsonb NOT NULL, actors integer[] NOT NULL,
        history jsonb NOT NULL, state varchar(20) NOT NULL, serial_no varchar(80),
        commitment varchar(20), created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(site_id,serial_no))""",
        "CREATE INDEX certificate_inbox ON certificate_requests USING gin(actors)",
        "CREATE INDEX certificate_history ON certificate_requests USING gin(history jsonb_path_ops)",
        "CREATE INDEX certificate_employee ON certificate_requests(employee_id,id DESC)",
        "CREATE INDEX certificate_site ON certificate_requests(site_id,id DESC)",
        """INSERT INTO permissions(code,description) VALUES
        ('certificates.manage','گواهی‌ها‌؛ مشاهده، ثبت برای پرسنل، انتقال مسئول و پیگیری تعهدات سایت'),
        ('certificates.settings','گواهی‌ها‌؛ تنظیم مراحل، مسئولان و متن اعلان‌های سایت')
        ON CONFLICT(code) DO NOTHING""",
    ]:
        op.execute(sql)


def downgrade():
    for table in ("role_permissions", "user_permissions"):
        op.execute(
            f"DELETE FROM {table} WHERE permission_id IN (SELECT id FROM permissions WHERE code IN ('certificates.manage','certificates.settings'))"
        )
    op.execute(
        "DELETE FROM permissions WHERE code IN ('certificates.manage','certificates.settings')"
    )
    op.drop_table("certificate_requests")
    op.drop_table("certificate_settings")
    op.drop_column("family_profiles", "employee_father_name")
