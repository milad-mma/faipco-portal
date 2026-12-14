"""
کارهای پس‌زمینه‌ی بکاپ (docs/backup.md): بکاپ دستی و آماده‌سازی بازیابی از نسخه‌ی روی سرور.
هر دو در Task جدا با Session جدا اجرا می‌شوند تا درخواست HTTP منتظر نماند؛ بکاپ همان Advisory Lock بکاپ زمان‌بندی‌شده را
می‌گیرد (دو بکاپ هم‌زمان یا بکاپ هم‌زمان با پاک‌سازی فایل‌های موقت اتوماسیون اجرا نمی‌شود).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger("faipco.backup")

_tasks: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    task = asyncio.get_running_loop().create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# ---------- بکاپ دستی ----------


async def _manual_backup(user_id: int | None, send: bool) -> None:
    from app.core.scheduler import _BACKUP_LOCK_KEY, _advisory_unlock, _try_advisory_lock
    from app.db.session import AsyncSessionLocal
    from app.services.backup_settings_service import BackupSettingsService, run_scheduled_backup

    async with AsyncSessionLocal() as db:
        if not await _try_advisory_lock(db, _BACKUP_LOCK_KEY):
            settings = await BackupSettingsService(db).get_settings()
            settings.last_run_at, settings.last_run_success = datetime.now(timezone.utc), False
            settings.last_run_message = "بکاپ دیگری (یا پاک‌سازی فایل‌های موقت) در حال اجراست؛ چند دقیقه بعد دوباره امتحان کنید."
            await db.commit()
            return
        try:
            await run_scheduled_backup(db, trigger="manual", user_id=user_id, send_to_destinations=send)
        except Exception:  # noqa: BLE001
            logger.exception("بکاپ دستی ناموفق بود")
        finally:
            await _advisory_unlock(db, _BACKUP_LOCK_KEY)


def start_manual_backup(user_id: int | None, send_to_destinations: bool) -> None:
    _spawn(_manual_backup(user_id, send_to_destinations))


async def run_retry_queue(*, force: bool) -> bool:
    """
    یک دور صف تلاش دوباره (services/backup_retry_queue.py) زیر قفل بکاپ. force=True: همه‌ی مقصدهای صف همین الان.
    خروجی: False اگر بکاپ دیگری در جریان بود (این دور رد شد).
    """
    from app.core.scheduler import _BACKUP_LOCK_KEY, _advisory_unlock, _try_advisory_lock
    from app.db.session import AsyncSessionLocal
    from app.services.backup_retry_queue import retry_due

    async with AsyncSessionLocal() as db:
        if not await _try_advisory_lock(db, _BACKUP_LOCK_KEY):
            return False
        try:
            await retry_due(db, force=force)
        except Exception:  # noqa: BLE001
            logger.exception("صف تلاش دوباره‌ی بکاپ ناموفق بود")
        finally:
            await _advisory_unlock(db, _BACKUP_LOCK_KEY)
    return True


def start_retry_now() -> None:
    _spawn(run_retry_queue(force=True))


# ---------- بازیابی از نسخه‌ی روی سرور ----------


def _stage_state_path() -> Path:
    from app.services.backup_service import _private_dir

    return _private_dir() / "restore-stage.json"


def write_stage_state(phase: str, message: str = "", filename: str | None = None) -> None:
    try:
        _stage_state_path().write_text(json.dumps({
            "phase": phase, "message": message, "filename": filename,
            "at": datetime.now(timezone.utc).isoformat(),
        }, ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        logger.warning("ثبت وضعیت آماده‌سازی بازیابی ناموفق بود")


def read_stage_state() -> dict | None:
    try:
        return json.loads(_stage_state_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


UPLOAD_CHUNK = 1 << 20


async def save_upload(file) -> Path:
    """فایل بکاپ آپلودی را تکه‌تکه (بدون خواندن کامل در RAM) در پوشه‌ی خصوصی بازیابی ذخیره می‌کند."""
    from app.services.backup_service import BackupError, _private_dir

    from uuid import uuid4
    dst = _private_dir() / f"upload-{uuid4().hex}.zip"
    try:
        dst.unlink(missing_ok=True)
        with open(dst, "xb") as out:
            while True:
                block = await file.read(UPLOAD_CHUNK)
                if not block:
                    break
                out.write(block)
    except OSError as e:
        dst.unlink(missing_ok=True)
        raise BackupError(f"ذخیره‌ی فایل بکاپ روی سرور ناموفق بود: {e}") from None
    os.chmod(dst, 0o600)
    return dst


async def _restore_upload(path: Path, password: str | None, other: Path | None = None, lock=None) -> None:
    from app.services.backup_archive import ArchiveError, stage_zip
    from app.services.backup_service import BackupError, _restore_staging_dir, schedule_restore

    try:
        write_stage_state("staging", "باز کردن فایل و بررسی همه‌ی فایل‌ها…")
        from app.services.storage_archive import storage_zip, restore_storage
        if await asyncio.to_thread(storage_zip,path):
            if other is None:
                verified = await asyncio.to_thread(restore_storage,path,password)
                write_stage_state("files_done", f"{len(verified)} فایل بررسی شد و موارد مفقود بازگردانده شد. دیتابیس تغییری نکرد.")
                return
            path, other = other, path
        if other is not None and not await asyncio.to_thread(storage_zip,other):
            raise ArchiveError("برای بازیابی کامل یک ZIP دیتابیس و یک ZIP فایل‌ها لازم است.")
        result = await asyncio.to_thread(stage_zip, path, _restore_staging_dir(), password)
        if other is not None:
            verified = await asyncio.to_thread(restore_storage,other,password,result)
            result["file_count"] = len(verified)
        write_stage_state(
            "scheduled",
            "بکاپ قدیمی (فقط دیتابیس) — بازیابی شروع شد." if result["legacy"]
            else f"بکاپ سالم است ({result['file_count']} فایل آپلودی)؛ بازیابی شروع شد.",
        )
        await asyncio.to_thread(schedule_restore, result["dump"], result["files_dir"])
    except (ArchiveError, BackupError) as e:
        write_stage_state("failed", str(e))
    except Exception as e:  # noqa: BLE001
        logger.exception("آماده‌سازی بازیابی ناموفق بود")
        write_stage_state("failed", f"آماده‌سازی بازیابی ناموفق بود: {e}")


    finally:
        path.unlink(missing_ok=True)
        if other:
            other.unlink(missing_ok=True)
        if lock is not None:
            lock.close()


def start_restore_upload(path: Path, password: str | None, other: Path | None = None) -> None:
    # Two workers can finish multipart uploads concurrently. Reserve the common
    # restore staging directory before either can remove its previous contents.
    import fcntl
    from app.services.backup_service import BackupError, _private_dir, get_restore_status
    lock = (_private_dir() / "restore-upload.lock").open("a")
    try:
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        if get_restore_status()["is_running"]:
            raise BlockingIOError
    except BlockingIOError:
        lock.close()
        path.unlink(missing_ok=True)
        if other:
            other.unlink(missing_ok=True)
        raise BackupError("بازیابی دیگری در حال اجراست.") from None
    write_stage_state("staging", "در صف…")
    _spawn(_restore_upload(path, password, other, lock))
