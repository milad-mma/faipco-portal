"""
Endpoint های پشتیبان‌گیری و بازیابی (همه با مجوز system.backup).

/backup/export          (GET)   دانلود یک بکاپ کامل (Schema + Data) به صورت ZIP
/backup/restore         (POST)  بازیابی یک بکاپ روی همین سرور (در پس‌زمینه)
/backup/restore-status  (GET)   وضعیت زنده آخرین بازیابی
/backup/settings        (GET/PUT) تنظیمات زمان‌بندی و مقصدهای راه‌دور
/backup/test-smb        (POST)  تست اتصال SMB
/backup/test-ftp        (POST)  تست اتصال FTP
/backup/test-destination/{kind} (POST) تست پوشه‌ی محلی، SFTP یا S3
/backup/run-now         (POST)  اجرای فوری بکاپ و ارسال به مقصدهای فعال
/backup/retry-queue     (GET)   صف تلاش دوباره‌ی ارسال‌های ناموفق؛ POST …/run: تلاش همین الان؛ DELETE …/{filename}: حذف از صف

بازیابی فقط برای همین سرور طراحی شده (نه Clone به سرور دیگر). چون بازیابی واقعی نیاز به متوقف‌کردن خودِ سرویس دارد (وگرنه
Connection Pool زنده‌ی سرویس روی همان جدول‌هایی که pg_restore می‌خواهد
بازسازی کند قفل می‌گیرد و pg_restore برای همیشه منتظر می‌ماند)، و چون این
درخواست HTTP از داخل همان سرویسی می‌آید که قرار است متوقف شود، خودِ کار
واقعی (توقف → pg_restore → migrate → روشن‌کردن دوباره) به یک اسکریپت
کاملاً مستقل واگذار می‌شود؛ این Endpoint فقط اعتبارسنجی می‌کند و آن
اسکریپت را راه می‌اندازد، بدون این‌که منتظر اتمامش بماند.
"""
import asyncio
import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_permission, require_superuser
from app.models.user import User
from app.core.security import decrypt_secret
from app.db.session import get_db
from app.schemas.backup import (
    BackupSettingsIn,
    BackupSettingsOut,
    DestinationTestIn,
    FtpTestConnectionIn,
    SmbTestConnectionIn,
)
from app.services.backup_service import (
    RESTORE_CONFIRMATION_PHRASE,
    BackupError,
    get_restore_status,
)
from app.services.backup_settings_service import BackupSettingsService
from app.services.backup_destinations import key_fingerprint
from app.services.remote_backup_service import RemoteBackupError, test_ftp_connection, test_smb_connection

logger = logging.getLogger("faipco.backup")
router = APIRouter()


@router.get("/export")
async def export_backup(
    current_user: User = Depends(require_permission("system.backup")),
):
    """
    یک جفت بکاپ می‌سازد و ZIP دیتابیس را با نام فایل دوم در هدر برمی‌گرداند. فایل موقت
    روی سرور بعد از تحویل پاک می‌شود. مجوز system.backup.
    """
    from urllib.parse import quote
    from fastapi.responses import FileResponse
    from starlette.background import BackgroundTask

    from app.core.scheduler import _BACKUP_LOCK_KEY, _advisory_unlock, _try_advisory_lock
    from app.db.session import AsyncSessionLocal
    from app.services.backup_archive import backup_dir
    from app.services.backup_settings_service import run_scheduled_backup

    async with AsyncSessionLocal() as db:
        if not await _try_advisory_lock(db, _BACKUP_LOCK_KEY):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="بکاپ دیگری در حال اجراست؛ کمی بعد دوباره امتحان کنید.")
        try:
            run = await run_scheduled_backup(
                db, trigger="download", user_id=current_user.id, send_to_destinations=False, keep_file=True
            )
        finally:
            await _advisory_unlock(db, _BACKUP_LOCK_KEY)
    if not run["filename"]:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=run["message"] or "ساخت بکاپ ناموفق بود")
    path = backup_dir() / run["filename"]
    return FileResponse(
        path, filename=run["filename"], media_type="application/zip",
        headers={"X-Database-Name": run["filename"], "X-Storage-Name": run["storage_filename"],
                 "Cache-Control":"private, no-store",
                 **({"X-Backup-Warning": quote(run["credential_warning"])} if run.get("credential_warning") else {})},
        background=BackgroundTask(lambda: path.unlink(missing_ok=True)),
    )


@router.get("/companion/{name}")
async def download_storage(name: str, _user=Depends(require_permission("system.backup"))):
    import re
    from fastapi.responses import FileResponse
    from starlette.background import BackgroundTask
    from app.services.backup_archive import backup_dir

    if not re.fullmatch(r"faipco-backup-\d{8}-\d{6}-[0-9a-f]{32}-storage\.zip",name):
        raise HTTPException(404)
    path = backup_dir()/name
    if not path.is_file() or path.is_symlink():
        raise HTTPException(404,"بکاپ فایل‌ها پیدا نشد. دوباره هر دو فایل را بسازید.")
    return FileResponse(path,filename=name,media_type="application/zip",
                        headers={"Cache-Control":"private, no-store"},
                        background=BackgroundTask(lambda: path.unlink(missing_ok=True)))


@router.get("/storage-check")
async def storage_check(db: AsyncSession=Depends(get_db), _user=Depends(require_superuser)):
    from app.services.storage_migration import audit
    return await audit(db)


@router.post("/storage-copy")
async def storage_copy(db: AsyncSession=Depends(get_db), _user=Depends(require_superuser)):
    from app.services.storage_migration import migrate
    try:
        state = await migrate(db)
        await db.commit()
        return state
    except (OSError,ValueError) as exc:
        await db.rollback()
        raise HTTPException(409, str(exc) if isinstance(exc,ValueError) else "انتقال انجام نشد. فضای دیسک و مجوز پوشه را بررسی کنید.") from None


@router.post("/restore", status_code=status.HTTP_202_ACCEPTED)
async def restore_backup(
    confirm: str = Form(..., description=f'برای تأیید باید دقیقاً "{RESTORE_CONFIRMATION_PHRASE}" ارسال شود'),
    password: str | None = Form(None, description="رمز فایل بکاپ (اگر فایل رمز دارد)"),
    companion: UploadFile | None = File(None),
    file: UploadFile = File(..., description="فایل ZIP بکاپ که از همین صفحه دانلود شده"),
    _user=Depends(require_permission("system.backup")),
):
    """
    داده و فایل‌های آپلودی فعلی را با محتوای فایل بکاپ جایگزین می‌کند (برگشت‌ناپذیر). فایل جریانی روی دیسک ذخیره و در
    پس‌زمینه باز و بررسی می‌شود (رمز، هش همه‌ی فایل‌ها)؛ فقط اگر سالم بود سرویس متوقف و جایگزینی انجام می‌شود و در شکست،
    داده و فایل‌های قبلی برمی‌گردند. وضعیت: GET /backup/restore-status. مجوز system.backup.
    """
    from app.services.backup_jobs import save_upload, start_restore_upload

    if confirm != RESTORE_CONFIRMATION_PHRASE:
        raise HTTPException(status_code=400, detail=f'برای تأیید، باید دقیقاً عبارت «{RESTORE_CONFIRMATION_PHRASE}» ارسال شود.')
    if (await asyncio.to_thread(get_restore_status))["is_running"]:
        raise HTTPException(status_code=409, detail="یک بازیابی دیگر در حال اجراست.")
    try:
        path = await save_upload(file)
        try:
            second = await save_upload(companion) if companion else None
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    except BackupError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    try:
        start_restore_upload(path, password or None, second)
    except BackupError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    return {
        "success": True,
        "message": "فایل دریافت شد و در حال بررسی است؛ اگر سالم باشد بازیابی خودکار ادامه پیدا می‌کند و سرویس چند لحظه "
        "در دسترس نخواهد بود.",
    }


@router.get("/restore-status")
async def restore_status(
    _user=Depends(require_permission("system.backup")),
):
    """
    وضعیت زنده آخرین Restore + مرحله‌ی آماده‌سازی (رمزگشایی/استخراج/بررسی هش) بازیابی از نسخه‌ی روی سرور. طبیعی است که
    همین Endpoint چند ثانیه (هنگام Stop/Start سرویس) در دسترس نباشد — فرانت‌اند با Retry مدیریت می‌کند.
    """
    from app.services.backup_jobs import read_stage_state

    result = await asyncio.to_thread(get_restore_status)
    result["stage"] = read_stage_state()
    return result


def _to_settings_out(settings) -> BackupSettingsOut:
    """ورودی: رکورد BackupSettings. خروجی: BackupSettingsOut بدون رمزها (فقط has_password)."""
    return BackupSettingsOut(
        schedule_enabled=settings.schedule_enabled,
        schedule_type=settings.schedule_type,
        schedule_hour=settings.schedule_hour,
        schedule_minute=settings.schedule_minute,
        schedule_weekday=settings.schedule_weekday,
        schedule_interval_hours=settings.schedule_interval_hours,
        smb_enabled=settings.smb_enabled,
        smb_host=settings.smb_host,
        smb_share=settings.smb_share,
        smb_path=settings.smb_path,
        smb_username=settings.smb_username,
        smb_has_password=bool(settings.smb_password_encrypted),
        smb_domain=settings.smb_domain,
        ftp_enabled=settings.ftp_enabled,
        ftp_host=settings.ftp_host,
        ftp_port=settings.ftp_port,
        ftp_username=settings.ftp_username,
        ftp_has_password=bool(settings.ftp_password_encrypted),
        ftp_path=settings.ftp_path,
        ftp_use_tls=settings.ftp_use_tls,
        local_enabled=settings.local_enabled,
        local_path=settings.local_path,
        sftp_enabled=settings.sftp_enabled,
        sftp_host=settings.sftp_host,
        sftp_port=settings.sftp_port,
        sftp_username=settings.sftp_username,
        sftp_has_password=bool(settings.sftp_password_encrypted),
        sftp_path=settings.sftp_path,
        sftp_host_key=settings.sftp_host_key,
        sftp_fingerprint=key_fingerprint(settings.sftp_host_key) if settings.sftp_host_key else None,
        s3_enabled=settings.s3_enabled,
        s3_endpoint=settings.s3_endpoint,
        s3_region=settings.s3_region,
        s3_bucket=settings.s3_bucket,
        s3_prefix=settings.s3_prefix,
        s3_access_key=settings.s3_access_key,
        s3_has_secret=bool(settings.s3_secret_key_encrypted),
        s3_path_style=settings.s3_path_style,
        verify_full=settings.verify_full,
        retention_mode=settings.retention_mode,
        retention_count=settings.retention_count,
        retention_days=settings.retention_days,
        email_enabled=settings.email_enabled,
        email_recipients=settings.email_recipients,
        has_archive_password=bool(settings.archive_password_encrypted),
        last_run_at=settings.last_run_at,
        last_run_success=settings.last_run_success,
        last_run_message=settings.last_run_message,
    )


@router.get("/settings", response_model=BackupSettingsOut)
async def get_backup_settings(
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("system.backup")),
):
    """
    تنظیمات فعلی بکاپ را برمی‌گرداند. مجوز system.backup.
    رمزهای عبور هرگز در پاسخ برنمی‌گردند — فقط smb_has_password/ftp_has_password (بولی).
    """
    settings = await BackupSettingsService(db).get_settings()
    return _to_settings_out(settings)


@router.put("/settings", response_model=BackupSettingsOut)
async def update_backup_settings(
    payload: BackupSettingsIn,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("system.backup")),
):
    """
    تنظیمات بکاپ را ذخیره و زمان‌بندی را به‌روز می‌کند. مجوز system.backup؛ 422 برای ورودی ناقص.
    برای رمزهای SMB/FTP: اگر خالی فرستاده شود، رمز ذخیره‌شده دست‌نخورده
    می‌ماند (نیازی به وارد‌کردن دوباره در هر ویرایش نیست).
    """
    try:
        settings = await BackupSettingsService(db).update_settings(payload)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from None
    return _to_settings_out(settings)


@router.post("/test-smb")
async def test_smb(
    payload: SmbTestConnectionIn,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("system.backup")),
):
    """
    اتصال به SMB را با اطلاعات ارسالی تست می‌کند. مجوز system.backup.
    خطا: 400 اگر رمزی در دسترس نباشد یا اتصال ناموفق باشد.
    """
    # رمز خالی یعنی استفاده از رمز ذخیره‌شده
    password = payload.password
    if not password:
        settings = await BackupSettingsService(db).get_settings()
        if not settings.smb_password_encrypted:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="رمز عبور وارد نشده و رمز ذخیره‌شده قبلی هم وجود ندارد.",
            )
        password = decrypt_secret(settings.smb_password_encrypted)

    try:
        # اتصال شبکه‌ای همگام (smbclient) در Thread جدا تا حلقه‌ی async معطل نشود
        await asyncio.to_thread(
            test_smb_connection,
            host=payload.host,
            share=payload.share,
            path=payload.path,
            username=payload.username,
            password=password,
            domain=payload.domain,
        )
    except RemoteBackupError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return {"success": True, "message": "اتصال به SMB با موفقیت برقرار شد."}


@router.post("/test-ftp")
async def test_ftp(
    payload: FtpTestConnectionIn,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("system.backup")),
):
    """
    اتصال به FTP/FTPS را با اطلاعات ارسالی تست می‌کند. مجوز system.backup.
    خطا: 400 اگر رمزی در دسترس نباشد یا اتصال ناموفق باشد.
    """
    # رمز خالی یعنی استفاده از رمز ذخیره‌شده
    password = payload.password
    if not password:
        settings = await BackupSettingsService(db).get_settings()
        if not settings.ftp_password_encrypted:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="رمز عبور وارد نشده و رمز ذخیره‌شده قبلی هم وجود ندارد.",
            )
        password = decrypt_secret(settings.ftp_password_encrypted)

    try:
        # اتصال شبکه‌ای همگام (ftplib) در Thread جدا تا حلقه‌ی async معطل نشود
        await asyncio.to_thread(
            test_ftp_connection,
            host=payload.host,
            port=payload.port,
            username=payload.username,
            password=password,
            path=payload.path,
            use_tls=payload.use_tls,
        )
    except RemoteBackupError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return {"success": True, "message": "اتصال به FTP با موفقیت برقرار شد."}


@router.post("/test-destination/{kind}")
async def test_destination(
    kind: str,
    payload: DestinationTestIn,
    db: AsyncSession = Depends(get_db),
    _user=Depends(require_permission("system.backup")),
):
    """
    تست پوشه‌ی محلی (local)، SFTP یا S3 با مقادیر فعلی فرم؛ رمز خالی = رمز ذخیره‌شده. برای SFTP کلید سرور و اثر انگشتش
    برمی‌گردد تا با «ذخیره تنظیمات» ثبت شود. مجوز system.backup. خطا: 400 با پیام فارسی.
    """
    from app.services import backup_destinations as D

    settings = await BackupSettingsService(db).get_settings()
    try:
        if kind == "local":
            message = await asyncio.to_thread(D.test_local, payload.local_path)
            return {"success": True, "message": message}
        if kind == "sftp":
            if not (payload.sftp_host and payload.sftp_username):
                raise RemoteBackupError("نام سرور و نام کاربری SFTP را وارد کنید")
            password = payload.sftp_password or (
                decrypt_secret(settings.sftp_password_encrypted) if settings.sftp_password_encrypted else ""
            )
            if not password:
                raise RemoteBackupError("رمز عبور SFTP وارد نشده و رمز ذخیره‌شده‌ای هم نیست")
            result = await asyncio.to_thread(
                D.test_sftp, host=payload.sftp_host.strip(), port=payload.sftp_port, username=payload.sftp_username,
                password=password, path=payload.sftp_path, host_key=payload.sftp_host_key,
                accept_new=payload.sftp_accept_new_key,
            )
            return {"success": True, **result}
        if kind == "s3":
            secret = payload.s3_secret_key or (
                decrypt_secret(settings.s3_secret_key_encrypted) if settings.s3_secret_key_encrypted else ""
            )
            message = await asyncio.to_thread(
                D.test_s3, endpoint=payload.s3_endpoint, region=payload.s3_region, bucket=(payload.s3_bucket or "").strip(),
                prefix=payload.s3_prefix, access_key=payload.s3_access_key or "", secret_key=secret,
                path_style=payload.s3_path_style,
            )
            return {"success": True, "message": message}
    except RemoteBackupError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from None
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="مقصد ناشناخته")


@router.post("/run-now", status_code=status.HTTP_202_ACCEPTED)
async def run_backup_now(
    send_to_destinations: bool = True,
    current_user: User = Depends(require_permission("system.backup")),
):
    """ساخت بکاپ همین الان در پس‌زمینه و ارسال به مقصدهای فعال؛ نتیجه در «آخرین اجرا» (GET /backup/settings). مجوز system.backup."""
    from app.services.backup_jobs import start_manual_backup

    start_manual_backup(current_user.id, send_to_destinations)
    return {"started": True, "message": "ساخت بکاپ در پس‌زمینه شروع شد؛ چند دقیقه بعد نتیجه در «آخرین اجرا» دیده می‌شود."}


@router.get("/retry-queue")
async def get_retry_queue(_user=Depends(require_permission("system.backup"))):
    """فایل‌های بکاپی که ارسالشان به یک یا چند مقصد ناموفق بوده و منتظر تلاش دوباره‌اند. مجوز system.backup."""
    from app.core.backup_dest_rules import LABELS, MAX_ATTEMPTS
    from app.services.backup_retry_queue import entry_version, list_entries

    try:
        entries = await asyncio.to_thread(list_entries, strict=True)
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "فهرست کامل صف بکاپ در دسترس نیست.") from exc
    return {
        "max_attempts": MAX_ATTEMPTS,
        "items": [
            {
                "filename": e["filename"],
                "version": entry_version(e),
                "created_at": e["created_at"],
                "size": e.get("size"),
                "destinations": [
                    {"kind": k, "label": LABELS.get(k, k), "attempts": v["attempts"],
                     "paused": bool(v.get("paused")),
                     "next_at": None if v.get("paused") else v["next_at"],
                     "last_error": v.get("last_error")}
                    for k, v in e["kinds"].items()
                ],
            }
            for e in entries
        ],
    }


@router.post("/retry-queue/run", status_code=status.HTTP_202_ACCEPTED)
async def run_retry_queue_now(_user=Depends(require_permission("system.backup"))):
    """همه‌ی ارسال‌های منتظر همین الان (در پس‌زمینه) دوباره امتحان می‌شوند. مجوز system.backup."""
    from app.services.backup_jobs import start_retry_now

    start_retry_now()
    return {"started": True, "message": "تلاش دوباره شروع شد؛ چند لحظه بعد صفحه را تازه کنید."}


@router.delete("/retry-queue/{filename}")
async def discard_retry_item(filename: str, version: str, db: AsyncSession = Depends(get_db),
                             _user=Depends(require_permission("system.backup"))):
    from app.services.backup_retry_queue import discard, entry_version, list_entries
    from app.core.scheduler import _BACKUP_LOCK_KEY, _advisory_unlock, _try_advisory_lock

    if not await _try_advisory_lock(db, _BACKUP_LOCK_KEY):
        raise HTTPException(409, "پشتیبان‌گیری در حال اجراست. صف را دوباره بررسی کنید.")
    try:
        entries = await asyncio.to_thread(list_entries, strict=True)
        item = next((e for e in entries if e["filename"] == filename), None)
        if not item:
            raise HTTPException(404, "این فایل در صف نیست")
        if entry_version(item) != version:
            raise HTTPException(409, "وضعیت صف تغییر کرده است. فهرست را دوباره بررسی کنید.")
        if not await asyncio.to_thread(discard, filename):
            raise HTTPException(404, "این فایل در صف نیست")
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "وضعیت صف را دوباره بررسی کنید.") from exc
    finally:
        await _advisory_unlock(db, _BACKUP_LOCK_KEY)
    return {"success": True}
