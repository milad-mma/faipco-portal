"""
صف تلاش دوباره برای ارسال‌های ناموفق بکاپ (docs/backup.md بخش «صف تلاش دوباره»).

وقتی ارسال یک بکاپ به یک یا چند مقصد شکست می‌خورد، همان فایل ZIP در /var/lib/faipco/backups/pending می‌ماند و کنارش
یک فایل JSON با مقصدهای باقی‌مانده، تعداد تلاش، زمان تلاش بعدی و آخرین خطا نوشته می‌شود. Job زمان‌بندی (هر ۵ دقیقه،
زیر قفل بکاپ) مقصدهای سررسیده را دوباره امتحان می‌کند:
- موفق → آن مقصد از صف خارج می‌شود (و از ورودی‌های قدیمی‌تر هم، چون بکاپ جدیدتر رسیده است)؛
- ناموفق → تلاش بعدی با فاصله‌ی بیشتر (core/backup_dest_rules.RETRY_DELAYS_MIN)؛ بعد از سقف تلاش فقط ارسال دستی ممکن است؛
- ورودی بدون مقصد باقی‌مانده با فایلش پاک می‌شود. حداکثر MAX_QUEUED_ARCHIVES مجموعه روی دیسک می‌ماند.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import uuid
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from app.core import backup_dest_rules as R

logger = logging.getLogger("faipco.backup_retry")


def pending_dir() -> Path:
    from app.services.backup_archive import backup_dir

    d = backup_dir() / "pending"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _meta_path(filename: str) -> Path:
    return pending_dir() / f"{filename}.json"


def _read(meta: Path) -> dict | None:
    try:
        return json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(entry: dict) -> None:
    meta = _meta_path(entry["filename"])
    tmp = meta.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(entry, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, meta)


def _remove(filename: str) -> None:
    d = pending_dir()
    (d / filename).unlink(missing_ok=True)
    (d / f"{filename}.json").unlink(missing_ok=True)


def list_entries(*, strict=False) -> list[dict]:
    """ورودی‌های صف، جدیدترین اول. هر ورودی: {filename, created_at, sha256, size, kinds: {kind: {attempts, next_at, last_error}}, given_up: {kind: error}}"""
    out = []
    from app.services.backup_archive import BACKUP_DIR

    # فقط خواندن: اگر پوشه هنوز ساخته نشده (هیچ بکاپی در صف نیست) چیزی نمی‌سازد و خطا نمی‌دهد
    if not (BACKUP_DIR / "pending").is_dir():
        return out
    for meta in pending_dir().glob("*.json"):
        entry = _read(meta)
        if not isinstance(entry, dict) or not R.parse_filename_ok(entry.get("filename", "")) or meta.name != entry["filename"] + ".json":
            if strict:
                raise ValueError("اطلاعات صف قابل خواندن نیست")
            continue
        if not (pending_dir() / entry["filename"]).is_file():
            if strict:
                raise ValueError("فایل صف موجود نیست")
            continue
        out.append(entry)
    out.sort(key=lambda e: e.get("created_at") or "", reverse=True)
    return out


def enqueue(local_path: Path, filename: str, sha256: str, created_at: datetime, failures: dict[str, str]) -> None:
    """
    فایل ZIP را به صف منتقل می‌کند (همان دیسک → os.replace) و مقصدهای ناموفق را با زمان تلاش بعدی ثبت می‌کند.
    failures: {kind: پیام خطا}. اگر صف از سقف بیشتر شود قدیمی‌ترین ورودی کنار می‌رود.
    """
    if not failures:
        return
    target = pending_dir() / filename
    os.replace(local_path, target)
    now = datetime.now(timezone.utc)
    entry = {
        "filename": filename,
        "created_at": created_at.isoformat(),
        "sha256": sha256,
        "size": target.stat().st_size,
        "tracked_pair": bool(_record_path(filename) and _record_path(filename).is_file()),
        "kinds": {
            k: {"attempts": 1, "next_at": R.next_retry_at(1, now).isoformat(), "last_error": msg[:500]}
            for k, msg in failures.items()
        },
        "given_up": {},
    }
    _write(entry)
    for name in R.entries_to_drop(list_entries()):
        logger.warning("صف تلاش دوباره‌ی بکاپ پر است؛ فایل قدیمی %s کنار گذاشته شد", name)
        _remove(name)


def note_success(kind: str, created_at: datetime, *, pair: dict) -> None:
    """یک بکاپ جدیدتر به kind رسید → همان مقصد از ورودی‌های قدیمی‌تر صف حذف می‌شود (دیگر لازم نیست)."""
    ts = created_at.isoformat()
    for entry in list_entries():
        if kind in entry["kinds"] and R.superseded_kinds(entry["created_at"], {kind: ts}):
            record = _record_path(entry["filename"])
            previous = _read(record) if record else None
            if (not previous or not pair.get("owner") or previous.get("owner") != pair["owner"]
                    or previous["destinations"].get(kind) != pair["destinations"][kind]
                    or previous["created_at"] != entry["created_at"]):
                continue
            entry["kinds"].pop(kind)
            _save_or_remove(entry)


def _save_or_remove(entry: dict) -> None:
    if entry["kinds"]:
        _write(entry)
    else:
        _remove(entry["filename"])


def discard(filename: str) -> bool:
    """حذف دستی یک ورودی از صف (دکمه‌ی «حذف از صف»). خروجی: آیا وجود داشت."""
    if not R.parse_filename_ok(filename) or not _meta_path(filename).exists():
        return False
    _remove(filename)
    return True


async def retry_due(db, *, force: bool = False) -> list[str]:
    """
    مقصدهای سررسیده‌ی صف را دوباره امتحان می‌کند (force=True: همه، بدون توجه به زمان). فراخواننده قفل بکاپ را دارد.
    خروجی: خلاصه‌ی نتیجه‌ها برای لاگ/نمایش.
    """
    from app.services.backup_settings_service import BackupSettingsService, deliver_to

    settings = await BackupSettingsService(db).get_settings()
    now = datetime.now(timezone.utc)
    report: list[str] = []
    latest = None
    for entry in sorted(list_entries(), key=lambda e: e["created_at"]):  # قدیمی‌ترین اول
        path = pending_dir() / entry["filename"]
        record = _record_path(entry["filename"])
        pair = _read(record) if record else None
        member = pair["members"].get(entry["filename"]) if pair else None
        if pair and (not member or pair["created_at"] != entry["created_at"] or
                     member["sha256"] != entry["sha256"]):
            raise ValueError("اطلاعات صف با جفت بکاپ همخوانی ندارد")
        for kind in list(entry["kinds"]):
            state = entry["kinds"][kind]
            if not force and (state.get("paused") or datetime.fromisoformat(state["next_at"]) > now):
                continue
            try:
                if entry.get("tracked_pair") and not pair:
                    raise ValueError("گزارش جفت بکاپ یافت نشد")
                if pair and pair.get("owner") and pair["owner"] != _owner():
                    raise ValueError("این ارسال متعلق به نصب دیگری است")
                if pair and pair["destinations"].get(kind) != destination_id(settings, kind):
                    raise ValueError("مقصد تغییر کرده است. یک بکاپ جدید تهیه کنید.")
                if await asyncio.to_thread(R.sha256_file, path) != entry["sha256"]:
                    raise ValueError("هش فایل صف معتبر نیست")
                msg = await deliver_to(db, settings, kind, path, entry["filename"], entry["sha256"])
            except Exception as e:  # noqa: BLE001 — هر خطا در صف ثبت شود
                if member:
                    member["delivery"][kind] = "failed"
                    save_pair(pair)
                state["attempts"] += 1
                state["last_error"] = str(e)[:500]
                nxt = R.next_retry_at(state["attempts"], now)
                if nxt is None:
                    # Keep the archive and failed destination available to a manual retry.
                    state["paused"] = True
                    report.append(f"{R.LABELS[kind]}: تلاش خودکار متوقف شد — {state['last_error']}")
                else:
                    state["next_at"] = nxt.isoformat()
                    report.append(f"{R.LABELS[kind]}: باز هم ناموفق — {state['last_error']}")
                continue
            if member:
                member["delivery"][kind] = "delivered"
                save_pair(pair)
                if settings.last_run_at == datetime.fromisoformat(pair["created_at"]):
                    latest = pair
            entry["kinds"].pop(kind)
            report.append(f"{R.LABELS[kind]}: با تلاش دوباره رسید ({entry['filename']}) — {msg}")
        _save_or_remove(entry)
    for line in report:
        logger.info("صف تلاش دوباره‌ی بکاپ: %s", line)
    if latest:
        settings.last_run_success = complete(latest)
        summary = ("هر دو فایل به همهٔ مقصدها ارسال شدند" if settings.last_run_success
                   else "ارسال جفت بکاپ هنوز کامل نیست")
        settings.last_run_message = (summary + "؛ بازیابی آزمایش نشده است. " + " | ".join(report))[:2000]
        await db.commit()
    return report


def entry_version(entry):
    import hashlib
    return hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()


def destination_id(settings, kind):
    """Match the destination after configuration changes without recording credentials."""
    import hashlib
    fields = {
        "local": "path", "smb": "host share path username domain",
        "ftp": "host port username path use_tls", "sftp": "host port username path host_key",
        "s3": "endpoint region bucket prefix path_style", "email": "recipients",
    }
    values = [getattr(settings, f"{kind}_{key}", None)
              for key in ["enabled", *fields[kind].split()]]
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def _record_path(filename):
    from app.services.backup_archive import backup_dir
    if not R.parse_filename_ok(filename) or not filename.endswith(("-database.zip", "-storage.zip")):
        return None
    directory = backup_dir() / "delivery"
    directory.mkdir(mode=0o700, exist_ok=True)
    return directory / (filename.rsplit("-", 1)[0] + ".json")


def save_pair(pair):
    path = _record_path(pair["database"])
    if not path:
        raise ValueError("شناسه جفت بکاپ معتبر نیست")
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as file:
        json.dump(pair, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temp, path)


def begin_pair(paths, hashes, created_at, settings, kinds):
    database, storage = (p.name for p in paths)
    if not database.endswith("-database.zip") or storage != database.removesuffix("database.zip") + "storage.zip":
        raise ValueError("دو فایل بکاپ هم‌مجموعه نیستند")
    pair = dict(owner=_owner(create=True), database=database, created_at=created_at.isoformat(), restore="untested",
                members={name: {"sha256": hashes[name], "captured": True,
                                "delivery": {k: "pending" for k in kinds}}
                         for name in (database, storage)},
                destinations={k: destination_id(settings, k) for k in kinds})
    save_pair(pair)
    return pair


def complete(pair):
    names = {pair["database"], pair["database"].removesuffix("database.zip") + "storage.zip"}
    return bool(pair["destinations"]) and set(pair["members"]) == names and all(
        member["captured"] and len(member["sha256"]) == 64 and
        all(member["delivery"].get(k) == "delivered" for k in pair["destinations"])
        for member in pair["members"].values()
    )


def _owner(*, create=False):
    """Local identity is independent of database restores and destination credentials."""
    from app.core.config import get_settings
    from app.services.backup_archive import BACKUP_DIR

    identity = BACKUP_DIR / ".installation-id"
    try:
        if create and not identity.exists():
            try:
                with identity.open("x") as f:
                    os.fchmod(f.fileno(), 0o600)
                    f.write(uuid.uuid4().hex)
            except FileExistsError:
                pass
        token = identity.read_text().strip()
        if not re.fullmatch("[0-9a-f]{32}", token):
            return None
        machine = Path("/etc/machine-id")
        host = machine.read_text().strip() if machine.is_file() else ""
        config = get_settings()
        return hashlib.sha256(json.dumps([token, host, config.APP_ENV, config.FRONTEND_URL]).encode()).hexdigest()
    except (OSError, ValueError):
        logger.warning("شناسه نصب خوانده نشد؛ پاک‌سازی غیرفعال است")
        return None


def retention_scope(settings, kind, current):
    """Read-only preview input. Ignore legacy, unverified and unrelated records."""
    from app.services.backup_archive import BACKUP_DIR

    owner = _owner()
    dest = destination_id(settings, kind)
    if not owner or current.get("owner") != owner:
        return {}
    eligible = {}
    for path in (BACKUP_DIR / "delivery").glob("faipco-backup-*.json"):
        row = _read(path)
        try:
            db = path.stem + "-database.zip"
            names = {db, path.stem + "-storage.zip"}
            if (not R.parse_filename_ok(db) or row["database"] != db or row["owner"] != owner
                    or row["destinations"][kind] != dest or set(row["members"]) != names):
                continue
            created = datetime.fromisoformat(row["created_at"])
            if created.tzinfo and all(
                m["captured"] is True and re.fullmatch("[0-9a-f]{64}", m["sha256"])
                and m["delivery"][kind] == "delivered" for m in row["members"].values()
            ):
                eligible[db] = created
        except (KeyError, TypeError, ValueError):
            continue
    return eligible if current["database"] in eligible else {}
