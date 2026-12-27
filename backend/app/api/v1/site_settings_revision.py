"""Optimistic concurrency for the existing site editor, without storing revisions."""
import hmac
import json

from fastapi import HTTPException, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.employee import EmployeeMapping
from app.models.leave_request import LeaveRequestMapping
from app.models.site import AttendanceMapping, Site, SiteConnection

SECTIONS = {"connection": SiteConnection, "mapping": EmployeeMapping,
            "attendance-mapping": AttendanceMapping, "leave-mapping": LeaveRequestMapping,
            "gps": Site}
HEADER = "X-Settings-Revision"


def revision(site_id, section, row):
    # Include the opaque encrypted value to detect a password-only edit. Never
    # decrypt or return it. Background synchronization must not block editing.
    values = None
    if row is not None:
        if section == "gps":
            keys = ("gps_latitude", "gps_longitude", "gps_radius_meters")
        else:
            keys = [c.key for c in row.__table__.columns
                    if c.key not in {"created_at", "updated_at"} and not c.key.startswith("last_sync_")]
        values = {k: getattr(row, k) for k in keys}
    message = json.dumps(["site-settings-v1", site_id, section, values],
                         sort_keys=True, default=str).encode()
    return f"{site_id}.{section}." + hmac.digest(get_settings().SECRET_KEY.encode(), message, "sha256").hex()


def snapshot(response: Response, site_id, section, row):
    response.headers[HEADER] = revision(site_id, section, row)
    response.headers["Cache-Control"] = "no-store"
    return row


async def check_revision(db: AsyncSession, site_id: int, section: str, expected: str | None):
    # Lock the parent first, including the case of two simultaneous creates.
    # The existing service commits the same transaction after validation.
    if not expected:
        raise HTTPException(409, "نسخهٔ فرم مشخص نیست. صفحه را دوباره باز کنید.")
    site = await db.scalar(select(Site).where(Site.id == site_id)
                           .execution_options(populate_existing=True).with_for_update())
    if site is None:
        raise HTTPException(404, "سایت یافت نشد")
    model = SECTIONS[section]
    row = site if model is Site else await db.scalar(
        select(model).where(model.site_id == site_id)
        .execution_options(populate_existing=True).with_for_update())
    if not hmac.compare_digest(expected.encode(), revision(site_id, section, row).encode()):
        raise HTTPException(409, "تنظیمات این بخش تغییر کرده است. وضعیت تازه را دریافت و بررسی کنید.")
    return row
