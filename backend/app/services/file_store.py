"""Immutable private objects. The database stores a relative key, size and SHA-256."""

import asyncio
import base64
import hashlib
import json
import os
import re
import tempfile
import uuid
from pathlib import Path, PurePosixPath

from app.core.config import get_settings

MODULES = {"employees", "family", "insurance", "notices", "android", "branding"}
EXT = {
    "application/pdf": "pdf",
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/bmp": "bmp",
    "image/gif": "gif",
    "image/tiff": "tif",
    "image/x-icon": "ico",
    "image/vnd.microsoft.icon": "ico",
    "image/svg+xml": "svg",
    "image/avif": "avif",
}
BRAND_KEYS = {"login_background_data", "app_logo_data", "app_logo_small_data", "pwa_icon_data", "favicon_data"}


def is_brand(key):
    return key in BRAND_KEYS or bool(re.fullmatch(r"surface_logo_[a-zA-Z0-9_]+_data", key))


def root():
    return Path(get_settings().STORAGE_DIR).resolve()


def safe_path(key):
    parts = PurePosixPath(key).parts
    if (
        not parts
        or "/".join(parts) != key
        or any(not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,239}", part) for part in parts)
    ):
        raise ValueError("مسیر فایل نامعتبر است")
    cfg = get_settings()
    if parts[0] == "automation" and len(parts) >= 3 and parts[1] == "objects":
        base = Path(cfg.OA_STORAGE_DIR).resolve()
    elif parts[0] == "recruitment" and len(parts) == 2:
        base = Path(cfg.CAREERS_RESUME_DIR).resolve()
    elif parts[0] in MODULES and len(parts) == (3 if parts[0] in ("employees", "insurance", "family") else 2):
        base = root()
        parts = ("storage", *parts)
    else:
        raise ValueError("پوشه نامعتبر است")
    path = base
    for part in parts[1:]:
        path = path / part
        if path.is_symlink():
            raise ValueError("پیوند نمادین مجاز نیست")
    return path


def clean(value):
    raw = str(value)
    if re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,80}", raw):
        return raw
    return "id-" + hashlib.sha256(raw.encode()).hexdigest()[:24]


def owner(code, site):
    return f"{clean(code)}-s{clean(site)}"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def reference(key, size, sha):
    return json.dumps({"key": key, "size": size, "sha256": sha}, separators=(",", ":"))


def metadata(ref, module=None):
    obj = json.loads(ref)
    if (
        not isinstance(obj, dict)
        or not isinstance(obj.get("key"), str)
        or not isinstance(obj.get("size"), int)
        or obj["size"] < 0
        or not re.fullmatch("[0-9a-f]{64}", str(obj.get("sha256", "")))
        or (module and not obj["key"].startswith(module + "/"))
    ):
        raise ValueError("مشخصات فایل نامعتبر است")
    return obj


def put(module, name, data, mime="", folder=None, *, migration_key=None):
    if module not in MODULES or not data:
        raise ValueError("فایل خالی یا نامعتبر")
    ext = "apk" if module == "android" else EXT.get(mime)
    if not ext:
        ext = (
            "png"
            if data.startswith(b"\x89PNG")
            else "jpg"
            if data.startswith(b"\xff\xd8")
            else "webp"
            if data[8:12] == b"WEBP"
            else "gif"
            if data.startswith(b"GIF")
            else "bin"
        )
    sha = digest(data)
    uid = (
        uuid.uuid5(uuid.NAMESPACE_URL, f"faipco/{migration_key}/{sha}").hex
        if migration_key
        else uuid.uuid4().hex
    )
    key = "/".join([module] + ([folder] if folder else []) + [f"{clean(name)}-{uid}.{ext}"])
    path = safe_path(key)
    root().mkdir(mode=0o700, parents=True, exist_ok=True)
    (root() / module).mkdir(mode=0o700, exist_ok=True)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    if migration_key and path.exists():
        if path.is_file() and path.stat().st_size == len(data) and digest(path.read_bytes()) == sha:
            return reference(key, len(data), sha)
        raise ValueError("نسخه متفاوتی از فایل مهاجرت موجود است. بررسی سلامت لازم است.")
    _publish_bytes(path, data, sha)
    return reference(key, len(data), sha)


def _publish_bytes(path, data, sha):
    """Publish fully verified bytes without overwriting any existing path."""
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        if digest(Path(tmp).read_bytes()) != sha:
            raise OSError("خطا در تطبیق فایل ذخیره شده")
        os.link(tmp, path)
        d = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(d)
        finally:
            os.close(d)
    finally:
        Path(tmp).unlink(missing_ok=True)


async def save(*args, **kwargs):
    return await asyncio.to_thread(put, *args, **kwargs)


def read(ref, fallback=None, module=None):
    if ref:
        try:
            info = metadata(ref, module)
            path = safe_path(info["key"])
            if path.is_file() and path.stat().st_size == info["size"]:
                data = path.read_bytes()
                if digest(data) == info["sha256"]:
                    return data
            return fallback if fallback and digest(fallback) == info["sha256"] else None
        except (OSError, ValueError, TypeError):
            return None
    return fallback


async def load(ref, fallback, module):
    return await asyncio.to_thread(read, ref, fallback, module) if ref else fallback


async def required(row, module):
    from fastapi import HTTPException

    data = await load(row.file_ref, row.data, module)
    if data is None:
        raise HTTPException(404, "فایل در دسترس نیست. برای بازیابی با مدیر سیستم تماس بگیرید.")
    return data


async def branding(raw):
    if not raw:
        return None
    if raw.startswith("{"):
        return await load(raw, None, "branding")
    try:
        return base64.b64decode(raw, validate=True)
    except ValueError:
        return None


async def available(raw, module="branding"):
    if not raw or not raw.startswith("{"):
        return bool(raw)

    def check():
        try:
            obj = metadata(raw, module)
            path = safe_path(obj["key"])
            return path.is_file() and path.stat().st_size == obj["size"]
        except (OSError, ValueError):
            return False

    return await asyncio.to_thread(check)


def _repair_photo(info, incoming):
    path = safe_path(info["key"])
    if info["size"] != len(incoming):
        raise ValueError("Inconsistent photo size metadata")
    try:
        stat = path.stat()
    except FileNotFoundError:
        root().mkdir(mode=0o700, parents=True, exist_ok=True)
        (root() / "employees").mkdir(mode=0o700, exist_ok=True)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        try:
            _publish_bytes(path, incoming, info["sha256"])
            return "repaired"
        except FileExistsError:
            # A concurrent restore may have won the atomic link.
            if read(reference(info["key"], len(incoming), info["sha256"]), module="employees") == incoming:
                return "unchanged"
            raise
    if not path.is_file() or stat.st_size != info["size"]:
        raise ValueError("Existing file conflicts with the stored photo")
    return "unchanged"  # Full on-disk SHA is checked by storage audit.


async def photo_sync_state(ref, legacy, incoming):
    if not ref:
        return "unchanged" if legacy == incoming else "changed"
    info = metadata(ref, "employees")
    if info["sha256"] != digest(incoming):
        return "changed"
    return await asyncio.to_thread(_repair_photo, info, incoming)
