"""Conservative cleanup. A linked account, even with a default password, is history."""
from __future__ import annotations

import hmac
import json

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.employee import Employee


def preview_token(actor_id, employees):
    rows = [(e.id, e.site_id, e.personnel_code, e.first_name, e.last_name,
             str(e.updated_at)) for e in employees]
    payload = json.dumps(["employee-cleanup-v1", actor_id, sorted(rows)]).encode()
    return hmac.digest(get_settings().SECRET_KEY.encode(), payload, "sha256").hex()


def _orphaned_inactive_query(site_ids):
    query = select(Employee).where(
        Employee.is_active.is_(False), Employee.is_manually_created.is_(False),
        Employee.file_ref.is_(None), Employee.photo_thumbnail.is_(None),
    )
    if site_ids is not None:
        query = query.where(Employee.site_id.in_(site_ids))
    # Includes all FK actions (even SET NULL), multiple roles per table, and users.
    for table in Employee.metadata.tables.values():
        for fk in table.foreign_keys:
            if fk.column is Employee.__table__.c.id:
                query = query.where(~select(1).select_from(table).where(
                    fk.parent == Employee.id).correlate(Employee).exists())
        for col in table.c:
            if "personnel_code" in col.name and not col.name.endswith("_column") and table is not Employee.__table__:
                query = query.where(~select(1).select_from(table).where(
                    col == Employee.personnel_code).correlate(Employee).exists())
    # Non-FK references in the 188 schema.
    return query.where(text("""
        NOT EXISTS (SELECT FROM feedback_messages WHERE referral_employee_id = employees.id)
        AND NOT EXISTS (SELECT FROM certificate_requests
            WHERE employees.id = ANY(actors)
               OR route @> jsonb_build_array(jsonb_build_object('ids',jsonb_build_array(employees.id)))
               OR route @> jsonb_build_array(jsonb_build_object('remote',jsonb_build_array(employees.id))))
        AND NOT EXISTS (SELECT FROM certificate_settings
            WHERE policy->'manager' = to_jsonb(employees.id)
               OR policy->'hr' @> jsonb_build_array(employees.id))
    """)).order_by(Employee.id).execution_options(populate_existing=True)


async def find_orphaned_inactive_employees(db: AsyncSession, site_ids=None):
    return list((await db.scalars(_orphaned_inactive_query(site_ids))).all())


async def delete_orphaned_inactive_employees(db: AsyncSession, site_ids, *, actor_id, token):
    conflict = HTTPException(409, "فهرست یا دسترسی تغییر کرده است. پیش‌نمایش را دوباره بگیرید.")
    if not token or not token.isascii() or not site_ids and site_ids is not None:
        raise conflict
    # Block writes to unkeyed references until commit. FK writers already take
    # KEY SHARE on the parent. Use a fresh statement after acquiring row locks.
    await db.execute(text("SET LOCAL lock_timeout = '3s'"))
    await db.execute(text("LOCK TABLE certificate_requests, certificate_settings, feedback_messages "
                          "IN SHARE ROW EXCLUSIVE MODE"))
    refs = await db.execute(text("""
        SELECT conrelid::regclass::text, attname FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=ANY(c.conkey)
        WHERE c.confrelid='employees'::regclass AND c.contype='f'
    """))
    known = {(t.name, fk.parent.name) for t in Employee.metadata.tables.values()
             for fk in t.foreign_keys if fk.column is Employee.__table__.c.id}
    if set(refs) - known:
        raise HTTPException(409, "وابستگی جدید پرسنل شناسایی شد. پاک‌سازی متوقف شد.")
    locked = list((await db.scalars(_orphaned_inactive_query(site_ids).with_for_update())).all())
    if not hmac.compare_digest(token, preview_token(actor_id, locked)):
        raise conflict
    checked = await find_orphaned_inactive_employees(db, site_ids)
    if not hmac.compare_digest(token, preview_token(actor_id, checked)):
        raise conflict
    for employee in locked:
        await db.delete(employee)
    await db.commit()
    return len(locked)
