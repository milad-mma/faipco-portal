"""Storage-only ZIP with immutable relative paths. No overwrite, even on restore."""

import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from app.core import backup_rules as rules
from app.services import file_store as fs
from app.services.backup_archive import (
    ArchiveError,
    CHUNK,
    _open_for_write,
    _copy_into,
    _zip_module,
    is_encrypted,
)

INDEX = "storage-manifest.json"
FORMAT = "faipco-storage-1"


def write_storage(path, password, items, set_id, db_hash):
    entries = []
    with _open_for_write(path, password) as z:
        for k, item in items.items():
            src = fs.safe_path(k)
            if item.get("temp") and not src.is_file():
                continue
            if not src.is_file():
                raise ArchiveError("فایل ارجاع‌شده موجود نیست. گزارش سلامت فایل‌ها را بررسی کنید.")
            size, sha = _copy_into(z, k, src)
            if (item.get("sha256") and sha != item["sha256"]) or size != item.get("size", size):
                raise ArchiveError("حجم یا هش فایل با دیتابیس مطابق نیست.")
            entries.append(dict(key=k, size=size, sha256=sha))
        z.writestr(
            INDEX, json.dumps(dict(format=FORMAT, set_id=set_id, database_sha256=db_hash, items=entries))
        )
    return len(entries)


def storage_zip(path):
    with zipfile.ZipFile(path) as z:
        return INDEX in z.namelist()


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def restore_storage(path, password, paired=None, *, verify_only=False):
    encrypted = is_encrypted(path)
    if encrypted and not password:
        raise ArchiveError("رمز فایل‌های پشتیبان لازم است.")
    zcls = _zip_module(password).AESZipFile if encrypted else zipfile.ZipFile
    with zcls(path) as z, tempfile.TemporaryDirectory(dir=path.parent) as temp:
        if encrypted:
            z.setpassword(password.encode())
        infos = z.infolist()
        if (
            len(infos) > rules.MAX_RESTORE_MEMBERS
            or z.getinfo(INDEX).file_size > 128 * 1024**2
            or sum(i.file_size for i in infos) > rules.MAX_RESTORE_BYTES
        ):
            raise ArchiveError("حجم یا تعداد فایل‌ها بیش از حد مجاز است.")
        manifest = json.loads(z.read(INDEX))
        if manifest.get("format") != FORMAT or not re.fullmatch("[0-9a-f]{32}", manifest["set_id"]):
            raise ArchiveError("قالب بکاپ فایل‌ها معتبر نیست.")
        if paired is not None and (
            paired.get("set_id") != manifest["set_id"]
            or paired.get("database_sha256") != manifest["database_sha256"]
        ):
            raise ArchiveError("دو فایل از یک نوبت پشتیبان‌گیری نیستند.")
        names = {i.filename: i.file_size for i in infos}
        if not re.fullmatch("[a-f0-9]{64}", manifest.get("database_sha256", "")):
            raise ArchiveError("شناسه محتوای دیتابیس در بکاپ فایل‌ها نامعتبر است.")
        entries = manifest["items"]
        if len(names) != len(infos) or len(names) != 1 + len(entries):
            raise ArchiveError("تعداد فایل‌های بکاپ نامعتبر است.")
        verified, publish = {}, []
        for index, raw in enumerate(entries):
            item = fs.metadata(json.dumps(raw))
            k = item["key"]
            dst = fs.safe_path(k)
            if k in verified or names.get(k) != item["size"]:
                raise ArchiveError("فهرست فایل‌ها ناقص یا تکراری است.")
            if k.startswith("recruitment/") and not re.fullmatch(r"recruitment/[0-9a-f]{48}\.pdf", k):
                raise ArchiveError("مسیر رزومه نامعتبر است.")
            target = Path(temp) / str(index)
            h = hashlib.sha256()
            with z.open(k) as src, target.open("xb") as out:
                for chunk in iter(lambda: src.read(CHUNK), b""):
                    out.write(chunk)
                    h.update(chunk)
            if h.hexdigest() != item["sha256"] or target.stat().st_size != item["size"]:
                raise ArchiveError("فایل آسیب دیده است.")
            verified[k] = item["sha256"]
            if verify_only:
                target.unlink()
            elif dst.exists():
                if not dst.is_file() or sha(dst) != item["sha256"]:
                    raise ArchiveError("فایل متفاوت با همین مسیر وجود دارد. فایل قبلی را بررسی کنید.")
                target.unlink()
            else:
                publish.append((target, k))
        # Validate everything before publishing any member. Never replace an existing file.
        for src, k in publish:
            dst = fs.safe_path(k)
            dst.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=dst.parent)
            try:
                with os.fdopen(fd, "wb") as out, src.open("rb") as f:
                    shutil.copyfileobj(f, out, CHUNK)
                    out.flush()
                    os.fsync(out.fileno())
                if sha(Path(tmp)) != verified[k]:
                    raise ArchiveError("نوشتن فایل روی دیسک ناموفق بود.")
                try:
                    os.link(tmp, dst)
                except FileExistsError:
                    winner = fs.safe_path(k)
                    if not winner.is_file() or sha(winner) != verified[k]:
                        raise ArchiveError("هم‌زمان فایل متفاوتی در مسیر مقصد ثبت شد.")
                src.unlink()
            finally:
                Path(tmp).unlink(missing_ok=True)
        return verified
