"""Clarify the assignment permission and retire the unused evaluator code.

Deleting the code cascades only to its role and direct grants. Downgrade
restores the catalog entry, not the old grants or their indirect site scope.
"""
from alembic import op

revision = "171"
down_revision = "170"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        UPDATE permissions
        SET description = 'تخصیص فرم به سمت‌ها و مدیریت انتساب‌ها'
        WHERE code = 'performance.assignments.manage'
    """)
    op.execute("DELETE FROM permissions WHERE code = 'performance.evaluate'")


def downgrade():
    op.execute("""
        INSERT INTO permissions (code, description)
        VALUES ('performance.evaluate', 'ارزیابی عملکرد پرسنل تحت مدیریت/سرپرستی')
        ON CONFLICT (code) DO NOTHING
    """)
    op.execute("""
        UPDATE permissions
        SET description = 'تولید و مدیریت انتساب‌های ارزیابی برای یک دوره'
        WHERE code = 'performance.assignments.manage'
          AND description = 'تخصیص فرم به سمت‌ها و مدیریت انتساب‌ها'
    """)
