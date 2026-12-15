"""Careers: anonymous application, authenticated HR management and public copy."""

from typing import Literal
import hashlib
import hmac
import json
import logging
import os
import secrets
import socket
import struct
from pathlib import Path
from fastapi import UploadFile
from fastapi.responses import FileResponse
from app.models.employee import Employee
from sqlalchemy import delete, or_
from app.core.permission_grants import grants_subquery
from app.core.ip_allowlist import get_client_ip
from app.core.config import get_settings
import re
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, func, update
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.deps import get_current_user
from app.db.session import get_db
from app.models.careers import (
    CareerApplication,
    CareerPageSetting,
    CareerForm,
    CareerOpening,
    CareerOpeningReviewer,
)
from app.models.site import Site
from app.core.site_access import get_sites_with_permission
from app.core.oa_html import sanitize_html, plain_text
from app.core.career_forms import (
    Definition,
    normalize_form,
    check_fields,
    validate_answers,
    jalali,
    today,
)
from app.services import notification_templates
from app.api.v1.endpoints.notification_templates import TemplatesIn
from app.services.career_access import visible_cases, recipients, grant_users, assigned_openings
from app.models.user import User

router = APIRouter()
DEFAULT_PAGE = {
    "title": "همکاری با فواد الیاف",
    "introduction": "برای همکاری با شرکت فواد الیاف فرم زیر را تکمیل کنید.",
    "instructions": "درج اطلاعات صحیح ضروری است. تکمیل این فرم تعهدی برای استخدام ایجاد نمی‌کند.",
    "is_open": True,
}
STATUSES = {"new", "reviewing", "interview", "accepted", "rejected", "archived"}


class CareerPageIn(BaseModel):
    title: str = Field(min_length=2, max_length=180)
    introduction: str = Field(min_length=5, max_length=8000)
    instructions: str = Field(min_length=5, max_length=8000)
    is_open: bool = True


class HrReviewIn(BaseModel):
    status: str
    hr_note: str = Field(default="", max_length=8000)


async def require_hr(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> User:
    if user.is_superuser:
        return user
    g = grants_subquery()
    allowed = await db.scalar(
        select(g.c.user_id)
        .where(g.c.user_id == user.id, g.c.code == "careers.manage")
        .limit(1)
    )
    if allowed is None:
        raise HTTPException(
            403, detail="دسترسی منابع انسانی برای پرونده‌های استخدامی لازم است"
        )
    return user


logger = logging.getLogger("faipco.careers")
# Keep outside web root and shared mounts; configure this path explicitly in production.
RESUME_DIR = Path(get_settings().CAREERS_RESUME_DIR)
MAX_RESUME_BYTES = 3 * 1024 * 1024
MAX_BODY_BYTES = 4 * 1024 * 1024
RATE_WINDOW_MINUTES = 60


def scan_pdf_with_clamav(content: bytes) -> None:
    """Optional local ClamAV INSTREAM; fail closed when configured but unavailable."""
    sock = get_settings().CAREERS_CLAMAV_SOCKET.strip()
    if not sock:
        return
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(10)
            connection.connect(sock)
            connection.sendall(b"zINSTREAM\0")
            for offset in range(0, len(content), 65536):
                chunk = content[offset : offset + 65536]
                connection.sendall(struct.pack(">I", len(chunk)) + chunk)
            connection.sendall(struct.pack(">I", 0))
            reply = connection.recv(4096)
        if b"OK" not in reply or b"FOUND" in reply:
            raise HTTPException(422, detail="رزومه در بررسی امنیتی تأیید نشد")
    except HTTPException:
        raise
    except Exception:
        logger.exception("ClamAV is configured but failed; rejecting resume")
        raise HTTPException(503, detail="بررسی امنیتی فایل در دسترس نیست")


async def store_resume(file: UploadFile | None) -> str | None:
    if file is None or not file.filename:
        return None
    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(422, detail="رزومه باید PDF باشد")
    content = await file.read(MAX_RESUME_BYTES + 1)
    if (
        len(content) > MAX_RESUME_BYTES
        or len(content) < 8
        or not content.startswith(b"%PDF-")
        or b"%%EOF" not in content[-2048:]
    ):
        raise HTTPException(422, detail="فایل PDF نامعتبر یا بزرگ‌تر از ۳ مگابایت است")
    if (
        b"/JavaScript" in content
        or b"/JS " in content
        or b"/Launch" in content
        or b"/EmbeddedFile" in content
    ):
        raise HTTPException(422, detail="فایل PDF دارای محتوای فعال یا پیوست است")
    # Run blocking socket scan outside async event loop.
    import asyncio

    await asyncio.to_thread(scan_pdf_with_clamav, content)
    RESUME_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    stored = secrets.token_hex(24) + ".pdf"
    destination = RESUME_DIR / stored
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(content)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return stored


async def get_page(db):
    return await db.get(CareerPageSetting, 1)


@router.get("/page")
async def public_page(db: AsyncSession = Depends(get_db)):
    record = await get_page(db)
    copy = (
        {k: getattr(record, k) for k in DEFAULT_PAGE} if record else dict(DEFAULT_PAGE)
    )
    fallback = await first_published(db)
    openings = await db.execute(
        select(CareerOpening, Site.name)
        .join(Site)
        .where(
            Site.is_active.is_(True),
            CareerOpening.state == "published",
            CareerOpening.starts <= today(),
            CareerOpening.ends >= today(),
        )
        .order_by(CareerOpening.ends, CareerOpening.id)
    )
    return {
        **copy,
        "general_forms": available_forms(record.general_forms if record else None, fallback),
        "openings": [opening_out(o, site, fallback) for o, site in openings]
        if copy["is_open"]
        else [],
    }


@router.put("/page")
async def save_page(
    payload: CareerPageIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_hr),
):
    if (
        not user.is_superuser
        and await get_sites_with_permission(db, user, "careers.manage") is not None
    ):
        raise HTTPException(403)
    await db.execute(select(func.pg_advisory_xact_lock(1751000160)))
    record = await get_page(db)
    if record is None:
        record = CareerPageSetting(id=1, **payload.model_dump(), updated_by=user.id)
        db.add(record)
    else:
        for key, value in payload.model_dump().items():
            setattr(record, key, value)
        record.updated_by = user.id
    await db.commit()
    return {"success": True}


@router.get("/applications/{application_id}/resume")
async def download_resume(
    application_id: int,
    field: str = "",
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_hr),
):
    a = await case_for(db, user, application_id)
    if a is None:
        raise HTTPException(404, detail="درخواست یافت نشد")
    name = (
        (a.details or {}).get("_files", {}).get(field)
        if field
        else (a.details or {}).get("_resume_file")
    )
    if not isinstance(name, str) or not re.fullmatch(r"[0-9a-f]{48}\.pdf", name):
        raise HTTPException(404, detail="رزومه‌ای ثبت نشده است")
    path = RESUME_DIR / name
    if not path.is_file() or path.is_symlink():
        raise HTTPException(404, detail="فایل رزومه یافت نشد")
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename="resume.pdf",
        content_disposition_type="attachment",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
    )


@router.get("/latest")
async def latest_application(
    after: int | None = None, db: AsyncSession = Depends(get_db), _user: User = Depends(require_hr)
):
    owned = assigned_openings(_user.id)
    latest = await db.scalar(
        select(func.max(CareerApplication.id)).where(
            visible_cases(_user),
            or_(
                CareerApplication.opening_id.is_(None),
                CareerApplication.opening_id.in_(owned),
            ),
        )
    )
    message = None
    if after is not None and latest and latest > after:
        from app.models.push_dispatch import PushDispatchJob
        from app.services.push_dispatch import business_event_key
        message = await db.scalar(select(PushDispatchJob.body).where(
            PushDispatchJob.key == business_event_key("careers", latest, "submitted", "new")
        ))
    return {"latest_id": latest or 0, "message": message}


@router.get("/access")
async def careers_access(_user: User = Depends(require_hr)):
    return {"allowed": True}


@router.get("/applications")
async def list_applications(
    page: int = 1,
    page_size: int = 20,
    opening_id: int | None = None,
    status_filter: str | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_hr),
):
    page = max(page, 1)
    page_size = min(100, max(1, page_size))
    query = select(CareerApplication).where(visible_cases(user))
    count_query = select(func.count(CareerApplication.id)).where(visible_cases(user))
    if opening_id is not None:
        cond = CareerApplication.opening_id == (opening_id or None)
        query = query.where(cond)
        count_query = count_query.where(cond)
    if status_filter in STATUSES:
        query = query.where(CareerApplication.status == status_filter)
        count_query = count_query.where(CareerApplication.status == status_filter)
    total = await db.scalar(count_query)
    items = (
        await db.scalars(
            query.order_by(CareerApplication.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return {
        "total": total,
        "items": [
            {
                "id": a.id,
                "full_name": a.full_name,
                "requested_position": a.requested_position,
                "status": a.status,
                "created_at": a.created_at,
            }
            for a in items
        ],
    }


@router.get("/applications/{application_id}")
async def get_application(
    application_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_hr),
):
    a = await case_for(db, user, application_id)
    if not a:
        raise HTTPException(404, detail="درخواست یافت نشد")
    claimed_name = (
        await db.scalar(select(User.username).where(User.id == a.claimed_by))
        if a.claimed_by
        else None
    )
    return {
        "claimed_name": claimed_name,
        "id": a.id,
        "full_name": a.full_name,
        "mobile": a.mobile,
        "requested_position": a.requested_position,
        "opening_id": a.opening_id,
        "claimed_by": a.claimed_by,
        "mine": a.claimed_by == user.id,
        "details": {k: v for k, v in a.details.items() if k != "_files"},
        "status": a.status,
        "hr_note": a.hr_note,
        "created_at": a.created_at,
    }


@router.delete("/applications/{application_id}")
async def delete_application(application_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(require_hr)):
    case = await case_for(db, user, application_id, lock=True)
    if not user.is_superuser and case.opening_id is None and case.claimed_by != user.id:
        raise HTTPException(403, "حذف درخواست عمومی فقط برای مسئول پرونده یا مدیر کل مجاز است")
    details = case.details or {}
    names = [details.get("_resume_file"), *(details.get("_files") or {}).values()]
    await db.delete(case)
    await db.commit()
    # PostgreSQL queues old and multi-field files atomically, with retries.
    if db.get_bind().dialect.name == "postgresql":
        return {"ok": True}
    # SQLite test/development fallback with no database trigger.
    remaining = (await db.scalars(select(CareerApplication.details))).all()
    used = {v for detail in remaining for v in
            [detail.get("_resume_file"), *(detail.get("_files") or {}).values()] if isinstance(v, str)}
    for name in set(n for n in names if isinstance(n, str)) - used:
        if re.fullmatch(r"[0-9a-f]{48}\.pdf", name):
            try:
                (RESUME_DIR / name).unlink(missing_ok=True)
            except OSError:
                logger.exception("Could not remove attachment %s for deleted recruitment application %d", name, application_id)
    return {"ok": True}


@router.put("/applications/{application_id}/review")
async def review(
    application_id: int,
    payload: HrReviewIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_hr),
):
    if payload.status not in STATUSES:
        raise HTTPException(422, detail="وضعیت نامعتبر است")
    a = await case_for(db, user, application_id, lock=True)
    if a.opening_id is None and a.claimed_by != user.id:
        raise HTTPException(409, "ابتدا رسیدگی به پرونده را بپذیرید")
    if not a:
        raise HTTPException(404, detail="درخواست یافت نشد")
    a.status, a.hr_note, a.changed_by = payload.status, payload.hr_note, user.id
    await db.commit()
    return {"success": True}


async def first_published(db):
    form = await db.scalar(select(CareerForm).where(CareerForm.revision > 0).order_by(CareerForm.id).limit(1))
    return [normalize_form({"id": form.id, "revision": form.revision, **form.published})] if form else []


def available_forms(stored, fallback):
    selected = [normalize_form(f) for f in stored or [] if f["id"] > 0]
    return selected or fallback


async def case_for(db, user, case_id, lock=False):
    q = select(CareerApplication).where(
        CareerApplication.id == case_id, visible_cases(user)
    )
    case = await db.scalar(q.with_for_update() if lock else q)
    if case is None:
        raise HTTPException(404, "پرونده یافت نشد")
    return case


@router.post("/applications/{case_id}/claim")
async def claim(
    case_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(require_hr)
):
    case = await case_for(db, user, case_id)
    if case.opening_id:
        raise HTTPException(409, "این پرونده مسئول موقعیت دارد")
    if case.claimed_by == user.id:
        return {"ok": True}
    claimed = await db.scalar(
        update(CareerApplication)
        .where(
            CareerApplication.id == case_id,
            CareerApplication.claimed_by.is_(None),
            CareerApplication.opening_id.is_(None),
        )
        .values(claimed_by=user.id, status="reviewing")
        .returning(CareerApplication.id)
    )
    if claimed is None:
        raise HTTPException(409, "این پرونده را کارشناس دیگری پذیرفته است")
    await db.commit()
    return {"ok": True}


def opening_out(row, site, fallback):
    return {
        **{
            k: getattr(row, k)
            for k in (
                "id",
                "title",
                "description",
                "description_html",
                "site_id",
                "starts",
                "ends",
                "edit_version",
                "state",
            )
        },
        "forms": available_forms(row.forms, fallback),
        "site_name": site,
    }


class FormEdit(BaseModel):
    id: int | None = None
    edit_version: int = 0
    definition: Definition
    publish: bool = False


@router.get("/workspace")
async def workspace(
    db: AsyncSession = Depends(get_db), user: User = Depends(require_hr)
):
    sites = await get_sites_with_permission(db, user, "careers.manage")
    sq = select(Site.id, Site.name).where(Site.is_active.is_(True))
    oq = select(CareerOpening, Site.name).join(Site)
    if sites is not None:
        sq = sq.where(Site.id.in_(sites))
        oq = oq.where(Site.id.in_(sites))
    if not user.is_superuser:
        oq = oq.where(or_(CareerOpening.owner_id == user.id, CareerOpening.id.in_(assigned_openings(user.id))))
    forms = await db.scalars(select(CareerForm).order_by(CareerForm.id))
    openings = (await db.execute(oq.order_by(CareerOpening.id.desc()))).all()
    fallback = await first_published(db)
    by_opening = {}
    if openings:
        rows = await db.execute(reviewer_profiles().add_columns(CareerOpeningReviewer.opening_id)
            .join(CareerOpeningReviewer, CareerOpeningReviewer.user_id == User.id)
            .where(CareerOpeningReviewer.opening_id.in_([o.id for o, _ in openings]))
            .order_by(Employee.last_name, User.username))
        for row in rows.mappings():
            by_opening.setdefault(row.opening_id, []).append(reviewer_info(row))
    return {
        "global": sites is None,
        "admin": user.is_superuser,
        "user_id": user.id,
        "sites": [
            dict(r) for r in (await db.execute(sq.order_by(Site.name))).mappings()
        ],
        "forms": [
            {
                "id": f.id,
                "draft": normalize_form(f.draft)
                if user.is_superuser or f.author_id == user.id
                else None,
                "published": normalize_form(f.published),
                "revision": f.revision,
                "edit_version": f.edit_version,
            }
            for f in forms
            if f.published or user.is_superuser or f.author_id == user.id
        ],
        "openings": [
            {**opening_out(o, n, fallback), "owner_id": o.owner_id, "reviewers": by_opening.get(o.id, [])}
            for o, n in openings
        ],
    }


def reviewer_profiles():
    return select(User.id, User.username, Employee.first_name, Employee.last_name, Employee.personnel_code).select_from(User).outerjoin(Employee, User.employee_id == Employee.id)


def reviewer_info(row):
    name = " ".join(part for part in (row.first_name, row.last_name) if part)
    return {"id": row.id, "username": row.username, "name": name or row.username, "personnel_code": row.personnel_code}


async def check_template_scope(db, user, site_id):
    sites = await get_sites_with_permission(db, user, "careers.manage")
    if sites is not None and (site_id is None or site_id not in sites):
        raise HTTPException(403, "دسترسی ویرایش متن اعلان در این محدوده را ندارید")
    if site_id is not None and not await db.get(Site, site_id):
        raise HTTPException(404, "سایت یافت نشد")


@router.get("/notification-templates")
async def get_templates(site_id: int | None = None, db: AsyncSession = Depends(get_db), user: User = Depends(require_hr)):
    await check_template_scope(db, user, site_id)
    return await notification_templates.list_templates(db, "careers", site_id)


@router.put("/notification-templates")
async def put_templates(data: TemplatesIn, site_id: int | None = None, db: AsyncSession = Depends(get_db), user: User = Depends(require_hr)):
    await check_template_scope(db, user, site_id)
    try:
        return await notification_templates.save_templates(db, "careers", site_id, data.texts)
    except notification_templates.TemplateError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/reviewers/{site_id}")
async def list_reviewers(site_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(require_hr)):
    sites = await get_sites_with_permission(db, user, "careers.manage")
    if sites is not None and site_id not in sites:
        raise HTTPException(403)
    stmt = reviewer_profiles().where(User.is_active.is_(True),
        or_(User.is_superuser.is_(True), User.id.in_(grant_users(site_id)))).order_by(Employee.last_name, User.username)
    return [reviewer_info(row) for row in (await db.execute(stmt)).mappings()]


@router.post("/forms")
async def edit_form(
    data: FormEdit, db: AsyncSession = Depends(get_db), user: User = Depends(require_hr)
):
    if data.publish:
        if not data.definition.fields:
            raise HTTPException(422, "حداقل یک فیلد بسازید")
        check_fields(data.definition.fields)
    if data.id:
        row = await db.get(CareerForm, data.id, with_for_update=True)
        if not row or not (user.is_superuser or row.author_id == user.id):
            raise HTTPException(404)
        if row.edit_version != data.edit_version:
            raise HTTPException(409, "فرم تغییر کرده است. دوباره باز کنید")
    else:
        row = CareerForm(author_id=user.id, revision=0, edit_version=0)
        db.add(row)
    row.draft = data.definition.model_dump()
    row.edit_version += 1
    if data.publish:
        row.revision += 1
        row.published = row.draft
    await db.commit()
    return {"id": row.id, "edit_version": row.edit_version}


class FormSelection(BaseModel):
    form_ids: list[int] = Field(min_length=1, max_length=1)


async def snapshots(db, ids, previous=()):
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "فرم تکراری انتخاب شده است")
    result = []
    for fid in ids:
        if fid <= 0:
            raise HTTPException(422, "یک فرم منتشرشده انتخاب کنید")
        old = next((s for s in previous if s["id"] == fid), None)
        if old:
            result.append(old)
        else:
            f = await db.get(CareerForm, fid)
            if not f or not f.published:
                raise HTTPException(422, "فرم منتشرشده یافت نشد")
            result.append({"id": f.id, "revision": f.revision, **f.published})
    return result


@router.put("/general-forms")
async def select_general(
    data: FormSelection,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_hr),
):
    if await get_sites_with_permission(db, user, "careers.manage") is not None:
        raise HTTPException(403)
    await db.execute(select(func.pg_advisory_xact_lock(1751000160)))
    page = await get_page(db)
    if not page:
        page = CareerPageSetting(id=1, **DEFAULT_PAGE)
        db.add(page)
    page.general_forms = await snapshots(db, data.form_ids)
    await db.commit()
    return {"ok": True}


class OpeningEdit(FormSelection):
    id: int | None = None
    edit_version: int = 0
    site_id: int
    title: str = Field(min_length=2, max_length=160)
    description: str = Field(default="", max_length=8000)
    description_html: str | None = Field(default=None, max_length=32000)
    starts: str
    ends: str
    state: Literal["draft", "published", "closed"]
    owner_id: int | None = None
    reviewer_ids: list[int] | None = Field(default=None, min_length=1)
    refresh_forms: bool = False


@router.post("/openings")
async def edit_opening(
    data: OpeningEdit,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_hr),
):
    sites = await get_sites_with_permission(db, user, "careers.manage")
    site = await db.get(Site, data.site_id)
    if not site or not site.is_active or sites is not None and site.id not in sites:
        raise HTTPException(403)
    start, end = jalali(data.starts), jalali(data.ends)
    if end < start:
        raise HTTPException(422, "پایان مهلت قبل از شروع است")
    if data.id:
        o = await db.get(CareerOpening, data.id, with_for_update=True)
        if not o or (
            not user.is_superuser and (o.owner_id != user.id or o.site_id != site.id)
        ):
            raise HTTPException(404)
        if o.edit_version != data.edit_version:
            raise HTTPException(409, "آگهی تغییر کرده است")
        if o.site_id != site.id:
            raise HTTPException(422, "برای سایت دیگر، آگهی جداگانه بسازید")
    else:
        o = CareerOpening(site_id=site.id, owner_id=user.id, forms=[], edit_version=0)
    transfer_owner = data.owner_id is not None and data.owner_id != o.owner_id
    if transfer_owner:
        if not user.is_superuser:
            raise HTTPException(403)
        allowed = await db.scalar(
            select(User.id).where(
                User.id == data.owner_id,
                User.is_active.is_(True),
                or_(User.is_superuser.is_(True), User.id.in_(grant_users(site.id))),
            )
        )
        if not allowed:
            raise HTTPException(422, "کارشناس برای این سایت دسترسی ندارد")
        o.owner_id = data.owner_id
    with db.no_autoflush:
        o.forms = await snapshots(db, data.form_ids, [] if data.refresh_forms else o.forms)
    html = sanitize_html(data.description_html) if data.description_html is not None else None
    description = plain_text(html) if html is not None else data.description.strip()
    if not description or len(description) > 8000:
        raise HTTPException(422, "شرح موقعیت باید بین ۱ تا ۸۰۰۰ نویسه داشته باشد")
    o.description_html = html
    o.title, o.description, o.starts, o.ends, o.state = (
        data.title.strip(),
        description,
        start,
        end,
        data.state,
    )
    o.edit_version += 1
    db.add(o)
    reviewer_ids = data.reviewer_ids
    if reviewer_ids is None and (not data.id or transfer_owner):
        reviewer_ids = [o.owner_id]
    if reviewer_ids is not None:
        selected = set(reviewer_ids)
        eligible = await db.scalars(select(User.id).where(
            User.id.in_(selected), User.is_active.is_(True),
            or_(User.is_superuser.is_(True), User.id.in_(grant_users(site.id))),
        ))
        if set(eligible) != selected:
            raise HTTPException(422, "مسئول رسیدگی باید فعال و دارای دسترسی استخدام در همین سایت باشد")
        await db.flush()
        await db.execute(delete(CareerOpeningReviewer).where(CareerOpeningReviewer.opening_id == o.id))
        db.add_all(CareerOpeningReviewer(opening_id=o.id, user_id=uid) for uid in selected)
    await db.commit()
    return {"id": o.id}


class Submission(BaseModel):
    opening_id: int | None = None
    versions: list[str] = Field(max_length=12)
    answers: dict
    consent: bool
    website: str = Field("", max_length=100)


async def submit(data, request, db, files):
    if data.website or not data.consent:
        raise HTTPException(422, "تأیید صحت اطلاعات الزامی است")
    page = await get_page(db)
    if page and not page.is_open:
        raise HTTPException(403, "ثبت درخواست بسته است")
    fallback = await first_published(db)
    forms = available_forms(page.general_forms if page else None, fallback)
    o = None
    if data.opening_id is not None:
        o = await db.get(CareerOpening, data.opening_id, with_for_update=True)
        if (
            not o
            or o.state != "published"
            or not o.starts <= today() <= o.ends
            or not (await db.get(Site, o.site_id)).is_active
        ):
            raise HTTPException(409, "مهلت ثبت برای این موقعیت پایان یافته است")
        forms = available_forms(o.forms, fallback)
    if not forms:
        raise HTTPException(409, "هنوز فرمی برای ثبت درخواست منتشر نشده است")
    if data.versions != [f"{s['id']}:{s['revision']}" for s in forms]:
        raise HTTPException(409, "فرم تغییر کرده است. نسخه جدید را باز کنید")
    if set(data.answers) - {str(s["id"]) for s in forms}:
        raise HTTPException(422, "شناسهٔ فرم معتبر نیست")
    roles, answers, used = {}, {}, set()
    for s in forms:
        fid = str(s["id"])
        definition = Definition.model_validate(s)
        values = validate_answers(
            definition.fields,
            data.answers.get(fid, {}),
            roles,
            {key: "PDF" for key in files},
            fid,
        )
        used.update(
            fid + "." + f.key
            for f in definition.fields
            if f.type == "pdf" and f.key in values
        )
        answers[fid] = values
    if used != set(files):
        raise HTTPException(422, "پیوست به فیلد فعال فرم مربوط نیست")
    digest = hmac.new(
        (
            get_settings().CAREERS_RATE_LIMIT_SECRET or get_settings().SECRET_KEY
        ).encode(),
        get_client_ip(request).encode(),
        hashlib.sha256,
    ).hexdigest()
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext(digest))))
    now = datetime.now(timezone.utc)
    if (
        await db.scalar(
            select(func.count(CareerApplication.id)).where(
                CareerApplication.ip_digest == digest,
                CareerApplication.created_at >= now - timedelta(hours=1),
            )
        )
        >= 3
    ):
        raise HTTPException(429, "تعداد درخواست‌ها بیش از حد مجاز است")
    mobile = roles.get("mobile", "")
    if mobile:
        await db.execute(
            select(
                func.pg_advisory_xact_lock(func.hashtext(mobile + str(data.opening_id)))
            )
        )
        if await db.scalar(
            select(CareerApplication.id)
            .where(
                CareerApplication.mobile == mobile,
                CareerApplication.opening_id == data.opening_id,
                CareerApplication.created_at >= now - timedelta(days=1),
            )
            .limit(1)
        ):
            raise HTTPException(429, "برای این موقعیت اخیراً درخواست ثبت کرده‌اید")
    stored = {}
    try:
        for key, file in files.items():
            stored[key] = await store_resume(file)
            if not stored[key]:
                raise HTTPException(422, "فایل نامعتبر است")
        case = CareerApplication(
            full_name=roles.get("name", "متقاضی"),
            mobile=mobile,
            requested_position=o.title if o else "همکاری عمومی",
            opening_id=data.opening_id,
            details={"forms": forms, "answers": answers, "_files": stored},
            ip_digest=digest,
        )
        db.add(case)
        await db.flush()
        from app.services.push_dispatch import business_event_key, enqueue_event_push

        await enqueue_event_push(
            db,
            await recipients(db, o),
            "/careers/admin",
            await notification_templates.render(db, o.site_id if o else None, "careers.submitted",
                position=case.requested_position, case_id=case.id),
            event_key=business_event_key("careers", case.id, "submitted", "new"),
        )
        await db.commit()
    except Exception:
        for name in stored.values():
            if name:
                (RESUME_DIR / name).unlink(missing_ok=True)
        raise
    return {"success": True}


@router.post("/apply", status_code=201)
async def apply(data: Submission, request: Request, db: AsyncSession = Depends(get_db)):
    if len(json.dumps(data.answers, ensure_ascii=False)) > 32000:
        raise HTTPException(413)
    return await submit(data, request, db, {})


@router.post("/apply-with-resume", status_code=201)
async def apply_files(request: Request, db: AsyncSession = Depends(get_db)):
    if int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
        raise HTTPException(413, "حجم مجموع فرم و پیوست‌ها از ۴ مگابایت بیشتر است")
    async with request.form(max_files=12, max_fields=1) as form:
        raw = form.get("data")
        if not isinstance(raw, str) or len(raw) > 32000:
            raise HTTPException(422, "اطلاعات فرم معتبر نیست")
        try:
            data = Submission.model_validate_json(raw)
        except ValueError:
            raise HTTPException(422, "اطلاعات فرم معتبر نیست")
        files = {k: v for k, v in form.multi_items() if k != "data"}
        if len(form.multi_items()) != len(files) + 1 or any(
            not hasattr(v, "filename") for v in files.values()
        ):
            raise HTTPException(422, "فایل معتبر نیست")
        if (
            sum(v.size or 0 for v in files.values()) + len(raw.encode())
            > MAX_BODY_BYTES
        ):
            raise HTTPException(413, "حجم مجموع پیوست‌ها بیش از حد مجاز است")
        return await submit(data, request, db, files)
