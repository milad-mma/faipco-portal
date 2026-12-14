"""Idempotent, row-locked migration. Never delete source bytes on upgrade or copy."""

import asyncio
import base64
import hashlib
import shutil
from collections import defaultdict

from sqlalchemy import text

from app.services import file_store as fs

# table, payload, pointer, module, label, ownership joins, extra columns
EMP = " JOIN employees e ON e.id="
SOURCES = (
    ("employees", "photo_thumbnail", "file_ref", "employees", "photo", "", "t.personnel_code,t.site_id"),
    (
        "profile_photo_requests",
        "image",
        "file_ref",
        "employees",
        "request",
        EMP + "t.employee_id",
        "e.personnel_code,e.site_id",
    ),
    (
        "profile_photo_requests",
        "thumbnail",
        "thumb_ref",
        "employees",
        "thumb",
        EMP + "t.employee_id",
        "e.personnel_code,e.site_id",
    ),
    (
        "family_documents",
        "data",
        "file_ref",
        "family",
        "document",
        " JOIN family_profiles f ON t.profile_id=f.id" + EMP + "f.employee_id",
        "e.personnel_code,e.site_id,t.content_type",
    ),
    (
        "insurance_documents",
        "data",
        "file_ref",
        "insurance",
        "contract",
        " JOIN insurance_members m ON m.id=t.member_id JOIN insurance_registrations i ON i.id=m.registration_id"
        + EMP
        + "i.employee_id",
        "e.personnel_code,e.site_id,i.contract_id,t.content_type",
    ),
    ("notice_attachments", "data", "file_ref", "notices", "notice", "", "t.notice_id,t.content_type"),
    (
        "mobile_app_releases",
        "data",
        "file_ref",
        "android",
        "portal",
        "",
        "t.version_code,t.version_name,t.sha256",
    ),
)
STAGE = "storage.copy."


async def inventory(db):
    # Called in the same repeatable-read transaction as pg_export_snapshot.
    items = {}

    def add(item):
        key = item["key"]
        if key in items and items[key] != item:
            raise ValueError("ارجاع ناسازگار به یک فایل")
        items[key] = item

    for table, blob, col, module, *_ in SOURCES:
        for raw in (await db.execute(text(f"SELECT {col} FROM {table} WHERE {col} IS NOT NULL"))).scalars():
            add(fs.metadata(raw, module))
    for k, v in await db.execute(text("SELECT key,value FROM system_settings WHERE key LIKE '%_data'")):
        if fs.is_brand(k.removeprefix(STAGE)) and v.startswith("{"):
            add(fs.metadata(v, "branding"))
    for resume, fields in await db.execute(
        text("""SELECT details->>'_resume_file',details->'_files'
            FROM career_applications WHERE details->>'_resume_file' IS NOT NULL OR details->'_files' IS NOT NULL""")
    ):
        for name in [resume, *(fields or {}).values()]:
            if name:
                add(dict(key="recruitment/" + name))
    for key, size, sha, status, state in await db.execute(
        text("""SELECT storage_key,size,sha256,status,state
        FROM oa_files WHERE storage_key IS NOT NULL AND status <> 'infected' AND storage_key NOT LIKE 'quarantine/%'""")
    ):
        if not key.startswith("objects/"):
            if state == "temp":
                continue
            raise ValueError("کلید فایل اتوماسیون نامعتبر است")
        add(dict(key="automation/" + key, size=size, sha256=sha, temp=state == "temp"))
    return items


def check_file(item):
    path = fs.safe_path(item["key"])
    if not path.is_file():
        return "missing", 0
    size = path.stat().st_size
    if item.get("size", size) != size:
        return "damaged", size
    if item.get("sha256"):
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != item["sha256"]:
                return "damaged", size
    return "ok", size


def inspect_files(items):
    groups = defaultdict(lambda: dict(count=0, size=0, missing=0, damaged=0, unlinked=0))
    for key, item in items.items():
        row = groups[key.split("/")[0]]
        row["count"] += 1
        status, size = check_file(item)
        row["size"] += size
        if status != "ok":
            row[status] += 1
    for name in fs.MODULES:
        directory = fs.root() / name
        if not directory.is_dir() or directory.is_symlink():
            continue
        for path in directory.rglob("*"):
            if path.is_file() and not path.is_symlink() and str(path.relative_to(fs.root())) not in items:
                groups[name]["unlinked"] += 1
    return dict(groups)


async def audit(db):
    items = await inventory(db)
    result = await asyncio.to_thread(inspect_files, items)
    pending = remaining = space = 0
    for table, blob, col, *_ in SOURCES:
        n, r, b = (
            await db.execute(
                text(f"""SELECT count(*),count(*) FILTER (WHERE {col} IS NULL),
          coalesce(sum(octet_length({blob})) FILTER (WHERE {col} IS NULL),0) FROM {table} WHERE {blob} IS NOT NULL""")
            )
        ).one()
        remaining += n
        pending += r
        space += int(b)
    for k, v, stage in await db.execute(
        text("""SELECT a.key,a.value,s.value FROM system_settings a
            LEFT JOIN system_settings s ON s.key='storage.copy.'||a.key WHERE a.key LIKE '%_data'""")
    ):
        if fs.is_brand(k) and v and not v.startswith("{"):
            remaining += 1
            if not stage:
                pending += 1
                space += len(v)
    folder = fs.root()
    while not folder.exists():
        folder = folder.parent
    return dict(
        groups=result, legacy=remaining, pending=pending, required=space, free=shutil.disk_usage(folder).free
    )


async def migrate(db, *, finalize=False, verified=None):
    """One transaction. No commits here. Idempotent file names on retry via saved references."""
    if not await db.scalar(text("SELECT pg_try_advisory_xact_lock(875312004)")):
        raise ValueError("بکاپ یا انتقال دیگری در حال اجراست.")
    if finalize and verified is None:
        raise ValueError("بکاپ تأییدشده لازم است.")
    state = await audit(db)
    if state["free"] < state["required"] + 64 * 1024**2:
        raise ValueError("فضای کافی برای انتقال وجود ندارد.")
    if finalize and (state["pending"] or any(r["missing"] or r["damaged"] for r in state["groups"].values())):
        raise ValueError("ابتدا انتقال و کنترل سلامت را کامل کنید.")

    async def verify(raw, data, module):
        if await fs.load(raw, None, module) != data:
            raise ValueError("نسخه روی دیسک مطابق دیتابیس نیست.")
        obj = fs.metadata(raw, module)
        if finalize and verified.get(obj["key"]) != obj["sha256"]:
            raise ValueError("این فایل در بکاپ تأییدشده وجود ندارد.")

    for table, blob, col, module, label, joins, extra in SOURCES:
        ids = (
            (await db.execute(text(f"SELECT id FROM {table} WHERE {blob} IS NOT NULL ORDER BY id")))
            .scalars()
            .all()
        )
        for id_ in ids:
            row = (
                (
                    await db.execute(
                        text(f"""SELECT t.{blob} AS payload,t.{col} AS ref,{extra}
                FROM {table} t {joins} WHERE t.id=:id FOR UPDATE OF t"""),
                        {"id": id_},
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise ValueError("مالک یکی از مدارک مشخص نیست. داده اصلی حفظ شد.")
            data = row["payload"]
            if data is None:
                continue
            if row.get("sha256") and await asyncio.to_thread(fs.digest, data) != row["sha256"]:
                raise ValueError("هش فایل APK با اطلاعات نسخه متفاوت است.")
            ref = row["ref"]
            if not ref and not finalize:
                folder = fs.owner(row["personnel_code"], row["site_id"]) if "personnel_code" in row else None
                tag = "-".join(
                    [label]
                    + [
                        str(row[k])
                        for k in ("notice_id", "contract_id", "version_name", "version_code")
                        if k in row
                    ]
                    + [str(id_)]
                )
                ref = await fs.save(
                    module, tag, data, row.get("content_type"), folder, migration_key=f"{table}/{id_}/{col}"
                )
            await verify(ref, data, module)
            await db.execute(
                text(f"UPDATE {table} SET {blob}=NULL WHERE id=:id")
                if finalize
                else text(f"UPDATE {table} SET {col}=:ref WHERE id=:id"),
                {"id": id_, "ref": ref},
            )
    for k, v in await db.execute(
        text("SELECT key,value FROM system_settings WHERE key LIKE '%_data' FOR UPDATE")
    ):
        if not fs.is_brand(k) or not v or v.startswith("{"):
            continue
        data = base64.b64decode(v, validate=True)
        raw = await db.scalar(text("SELECT value FROM system_settings WHERE key=:key"), {"key": STAGE + k})
        if not raw and not finalize:
            raw = await fs.save("branding", k[:-5], data, migration_key=k)
            await db.execute(
                text("INSERT INTO system_settings(key,value) VALUES (:key,:v)"), {"key": STAGE + k, "v": raw}
            )
        await verify(raw, data, "branding")
        if finalize:
            await db.execute(text("UPDATE system_settings SET value=:v WHERE key=:key"), {"v": raw, "key": k})
            await db.execute(text("DELETE FROM system_settings WHERE key=:key"), {"key": STAGE + k})
    return await audit(db)
