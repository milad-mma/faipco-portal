"""
سرویس آپلود بکاپ به سرور راه‌دور (SMB/FTP) + بررسی سالم رسیدن + اعمال Retention روی همان سرور.
(SFTP، S3 و پوشه‌ی محلی: services/backup_destinations.py)

SMB: از ابزار خط‌فرمان smbclient (بخش samba-client، باید در install.sh نصب
شود) استفاده می‌شود - بدون نیاز به mount/دسترسی root، برخلاف mount.cifs که
نیاز به root دارد.

FTP: از ftplib استاندارد پایتون استفاده می‌شود؛ اگر use_tls=True باشد، از
FTP_TLS (یعنی FTPS - رمزنگاری‌شده) استفاده می‌شود، نه FTP خام (که رمز عبور
را واضح روی شبکه می‌فرستد).

Retention: به‌جای تکیه به تاریخ فایل که سرورهای SMB/FTP مختلف آن را با
فرمت‌های متفاوت گزارش می‌دهند (پردازش غیرقابل‌اعتماد)، از خودِ نام فایل
(faipco-backup-YYYYMMDD-HHMMSS.zip و پسوندهای قدیمی‌تر)
تاریخ استخراج می‌شود؛ مرتب‌سازی بر همین اساس انجام می‌شود.
"""
from __future__ import annotations

import ftplib
from contextlib import suppress
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

# الگوی نام فایل بکاپ؛ گروه ۱ زمان ساخت (UTC) است
BACKUP_FILENAME_PATTERN = re.compile(r"faipco-backup-(\d{8}-\d{6})(?:-[a-f0-9]{32}-(?:database|storage))?\.zip")


class RemoteBackupError(Exception):
    """خطای اتصال/آپلود/حذف روی مقصد SMB یا FTP با پیام قابل‌نمایش."""
    pass


def _parse_backup_timestamp(filename: str) -> datetime | None:
    """ورودی: نام فایل. خروجی: زمان ساخت بکاپ (UTC) از روی نام، یا None اگر با الگو نخواند."""
    match = BACKUP_FILENAME_PATTERN.fullmatch(filename)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _files_to_delete_for_retention(
    filenames: list[str], *, mode: str, retention_count: int, retention_days: int,
    eligible: dict[str, datetime], current: str,
) -> list[str]:
    """Pure preview. A delayed or incomplete set must never evict a good pair."""
    names = set(filenames)

    def storage(db):
        return db.removesuffix("database.zip") + "storage.zip"

    if current not in eligible or any(ts >= eligible[current] for n, ts in eligible.items() if n != current):
        return []
    complete = sorted((db for db in eligible if db.endswith("-database.zip")
                       and _parse_backup_timestamp(db) and db in names and storage(db) in names),
                      key=eligible.get, reverse=True)
    if not complete or complete[0] != current:
        return []
    if mode == "count" and retention_count >= 1:
        obsolete = complete[retention_count:]
    elif mode == "days" and retention_days >= 1:
        cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
        obsolete = [db for db in complete[1:] if eligible[db] < cutoff]
    else:
        return []
    return [name for db in obsolete for name in (db, storage(db))]


# ==================== SMB ====================


def _find_smbclient_binary() -> str:
    """مسیر اجرایی smbclient را از PATH یا مسیر پیش‌فرض برمی‌گرداند."""
    found = shutil.which("smbclient")
    return found or "/usr/bin/smbclient"


def _smb_auth_string(username: str, password: str, domain: str | None) -> str:
    """
    محتوای فایل احراز هویت smbclient (--authentication-file) را از نام کاربری، رمز و دامنه اختیاری می‌سازد.
    رمز دیگر در آرگومان خط فرمان (-U user%pass) قرار نمی‌گیرد تا در فهرست فرآیندها (ps) دیده نشود.
    """
    lines = [f"username = {username}", f"password = {password}"]
    if domain:
        lines.append(f"domain = {domain}")
    return "\n".join(lines) + "\n"


def _run_smbclient(target: str, auth: str, command: str, *, timeout: int = 60, directory: str | None = None) -> str:
    """
    یک فرمان smbclient روی target اجرا می‌کند و stdout+stderr را برمی‌گرداند.
    auth محتوای فایل احراز هویت است (خروجی _smb_auth_string) که در یک فایل موقت 0600 نوشته و بعد از اجرا حذف می‌شود.
    خطا: RemoteBackupError اگر ابزار نصب نباشد یا Timeout شود.
    """
    smbclient = _find_smbclient_binary()
    # فایل موقت فقط برای مالک خوانا (mkstemp با 0600 می‌سازد)؛ در پایان حتماً حذف می‌شود
    fd, auth_path = tempfile.mkstemp(prefix="faipco-smb-auth-", suffix=".conf")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(auth)
        os.chmod(auth_path, 0o600)
        try:
            result = subprocess.run(
                [smbclient, target, "--authentication-file", auth_path, *(["-D", directory] if directory else []), "-c", command],
                capture_output=True,
                timeout=timeout,
            )
        except FileNotFoundError as e:
            raise RemoteBackupError(
                "ابزار smbclient روی این سرور پیدا نشد — بسته samba-client باید نصب باشد."
            ) from e
        except subprocess.TimeoutExpired as e:
            raise RemoteBackupError("اتصال به سرور SMB بیش‌ازحد طول کشید (Timeout).") from e
    finally:
        try:
            os.unlink(auth_path)
        except OSError:
            pass
    output = result.stdout.decode(errors="ignore") + result.stderr.decode(errors="ignore")
    if directory is not None and (result.returncode or re.search(r"NT_STATUS_(?!OK)\w+", output)):
        raise RemoteBackupError("اجرای دستور روی مقصد SMB ناموفق بود")
    return output


def test_smb_connection(
    *, host: str, share: str, path: str | None, username: str, password: str, domain: str | None
) -> None:
    """اتصال به Share (و ورود به مسیر اختیاری) را با ls تست می‌کند. خطا: RemoteBackupError."""
    target = f"//{host}/{share}"
    auth = _smb_auth_string(username, password, domain)
    cmd = f'cd "{path.strip("/")}"; ls' if path else "ls"
    output = _run_smbclient(target, auth, cmd)
    # smbclient خطاها را با کدهای NT_STATUS_* در خروجی گزارش می‌دهد
    if "NT_STATUS" in output and "NT_STATUS_OK" not in output:
        raise RemoteBackupError(f"اتصال به SMB ناموفق بود: {output.strip()[:500]}")


def upload_to_smb(
    file_path: Path,
    remote_filename: str,
    *,
    host: str,
    share: str,
    path: str | None,
    username: str,
    password: str,
    domain: str | None,
) -> None:
    """
    فایل محلی را با نام remote_filename در Share/مسیر آپلود می‌کند و پوشه‌های لازم را می‌سازد.
    خطا: RemoteBackupError اگر پیام موفقیت در خروجی نباشد.
    """
    target = f"//{host}/{share}"
    auth = _smb_auth_string(username, password, domain)

    commands = []
    if path:
        # هر پوشه تو در تو را جدا mkdir می‌کنیم - smbclient یک mkdir تو در
        # تو یک‌جا نمی‌سازد. خطای «از قبل هست» بی‌ضرر است و نادیده گرفته می‌شود.
        accumulated = ""
        for part in [p for p in path.strip("/").split("/") if p]:
            accumulated = f"{accumulated}/{part}" if accumulated else part
            commands.append(f'mkdir "{accumulated}"')
        commands.append(f'cd "{path.strip("/")}"')
    commands.append(f'put "{file_path}" "{remote_filename}"')

    # اجرای همه فرمان‌ها در یک نشست smbclient
    output = _run_smbclient(target, auth, "; ".join(commands), timeout=300)
    if "putting file" not in output.lower():  # پیام موفقیت put در smbclient
        raise RemoteBackupError(f"آپلود به SMB ناموفق بود: {output.strip()[:800]}")


def list_smb_backup_filenames(
    *, host: str, share: str, path: str | None, username: str, password: str, domain: str | None
) -> list[str]:
    """خروجی: نام فایل‌های بکاپ پرتال موجود در مسیر SMB."""
    target = f"//{host}/{share}"
    auth = _smb_auth_string(username, password, domain)
    output = _run_smbclient(target, auth, "ls", directory=(path or "").strip("/"))
    return [fields[0] for line in output.splitlines() if (fields := line.split())
            and BACKUP_FILENAME_PATTERN.fullmatch(fields[0]) and len(fields) >= 2
            and (fields[1].isdigit() or (len(fields) >= 3 and fields[2].isdigit() and "D" not in fields[1]))]


def delete_smb_file(
    filename: str, *, host: str, share: str, path: str | None, username: str, password: str, domain: str | None
) -> None:
    """یک فایل را از مسیر SMB حذف می‌کند."""
    target = f"//{host}/{share}"
    auth = _smb_auth_string(username, password, domain)
    _run_smbclient(target, auth, f'del "{filename}"', directory=(path or "").strip("/"))


def apply_smb_retention(
    *,
    host: str,
    share: str,
    path: str | None,
    username: str,
    password: str,
    domain: str | None,
    mode: str,
    retention_count: int,
    retention_days: int,
    eligible: dict[str, datetime],
    current: str,
) -> int:
    """بکاپ‌های اضافی/قدیمی روی SMB را طبق سیاست نگهداری حذف می‌کند. خروجی: تعداد حذف‌شده."""
    filenames = list_smb_backup_filenames(
        host=host, share=share, path=path, username=username, password=password, domain=domain
    )
    to_delete = _files_to_delete_for_retention(
        filenames, eligible=eligible, current=current, mode=mode, retention_count=retention_count, retention_days=retention_days
    )
    for name in to_delete:
        delete_smb_file(name, host=host, share=share, path=path, username=username, password=password, domain=domain)
    return len(to_delete)


def verify_smb_file(
    remote_filename: str, expected_size: int, expected_sha256: str | None, *, host: str, share: str,
    path: str | None, username: str, password: str, domain: str | None,
) -> None:
    """
    بررسی سالم رسیدن فایل روی SMB: حجم فایل روی Share باید با فایل اصلی برابر باشد؛ اگر expected_sha256 داده شود فایل دوباره
    دانلود و هش آن مقایسه می‌شود (بررسی کامل). خطا: RemoteBackupError.
    """
    target = f"//{host}/{share}"
    auth = _smb_auth_string(username, password, domain)
    prefix = f'cd "{path.strip("/")}"; ' if path else ""
    output = _run_smbclient(target, auth, f'{prefix}ls "{remote_filename}"')
    m = re.search(re.escape(remote_filename) + r"\s+[A-Z]*\s+(\d+)\s", output)
    if not m:
        raise RemoteBackupError(f"فایل بعد از آپلود روی SMB پیدا نشد: {output.strip()[:300]}")
    if int(m.group(1)) != expected_size:
        raise RemoteBackupError(f"حجم فایل روی SMB ({m.group(1)} بایت) با فایل اصلی ({expected_size} بایت) برابر نیست")
    if expected_sha256:
        fd, tmp = tempfile.mkstemp(prefix="faipco-verify-", suffix=".zip")
        os.close(fd)
        try:
            _run_smbclient(target, auth, f'{prefix}get "{remote_filename}" "{tmp}"', timeout=1800)
            if _sha256_path(tmp) != expected_sha256:
                raise RemoteBackupError("هش فایل دانلودشده از SMB با فایل اصلی نمی‌خواند — فایل سالم نرسیده است")
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _sha256_path(path: str) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ==================== FTP ====================


def _connect_ftp(host: str, port: int, username: str, password: str, use_tls: bool) -> ftplib.FTP:
    """به سرور FTP (یا FTPS اگر use_tls) وصل و وارد می‌شود. خروجی: شیء FTP. خطا: RemoteBackupError."""
    ftp = None
    stage = "اتصال به سرور FTP"
    try:
        ftp = ftplib.FTP_TLS() if use_tls else ftplib.FTP()
        ftp.connect(host, port, timeout=30)
        stage = "برقراری TLS و ورود به سرور FTPS" if use_tls else "ورود به سرور FTP"
        ftp.login(username, password)
        if use_tls:
            stage = "فعال‌سازی رمزنگاری کانال داده FTPS"
            ftp.prot_p()
        return ftp
    except ftplib.all_errors as e:
        if ftp is not None:
            with suppress(OSError):
                ftp.close()
        detail = str(e).strip() or type(e).__name__
        if password:
            detail = detail.replace(password, "***")
        raise RemoteBackupError(f"{stage} ناموفق بود: {detail}") from e


def _ftp_ensure_path(ftp: ftplib.FTP, path: str | None) -> None:
    """پوشه کاری را به path تغییر می‌دهد و پوشه‌های ناموجود را می‌سازد."""
    if not path:
        return
    # برای هر بخش مسیر: ورود به پوشه، و در صورت نبود ساخت آن
    for part in [p for p in path.strip("/").split("/") if p]:
        try:
            ftp.cwd(part)
        except ftplib.error_perm:
            ftp.mkd(part)
            ftp.cwd(part)


def test_ftp_connection(
    *, host: str, port: int, username: str, password: str, path: str | None, use_tls: bool
) -> None:
    """اتصال، ورود و دسترسی به مسیر FTP را تست می‌کند. خطا: RemoteBackupError."""
    ftp = _connect_ftp(host, port, username, password, use_tls)
    try:
        _ftp_ensure_path(ftp, path)
        ftp.nlst()
    except ftplib.all_errors as e:
        raise RemoteBackupError(f"اتصال FTP برقرار شد ولی بررسی مسیر ناموفق بود: {e}") from e
    finally:
        try:
            ftp.quit()
        except Exception:  # noqa: BLE001
            ftp.close()


def upload_to_ftp(
    file_path: Path,
    remote_filename: str,
    *,
    host: str,
    port: int,
    username: str,
    password: str,
    path: str | None,
    use_tls: bool,
) -> None:
    """فایل محلی را با نام remote_filename در مسیر FTP آپلود (STOR) می‌کند. خطا: RemoteBackupError."""
    ftp = _connect_ftp(host, port, username, password, use_tls)
    try:
        _ftp_ensure_path(ftp, path)
        with file_path.open("rb") as f:
            ftp.storbinary(f"STOR {remote_filename}", f)
    except ftplib.all_errors as e:
        raise RemoteBackupError(f"آپلود به FTP ناموفق بود: {e}") from e
    finally:
        try:
            ftp.quit()
        except Exception:  # noqa: BLE001
            ftp.close()


def verify_ftp_file(
    remote_filename: str, expected_size: int, expected_sha256: str | None, *, host: str, port: int, username: str,
    password: str, path: str | None, use_tls: bool,
) -> None:
    """بررسی سالم رسیدن فایل روی FTP: حجم (فرمان SIZE) و در بررسی کامل، هش فایل دوباره خوانده‌شده. خطا: RemoteBackupError."""
    import hashlib

    ftp = _connect_ftp(host, port, username, password, use_tls)
    try:
        _ftp_ensure_path(ftp, path)
        ftp.voidcmd("TYPE I")
        try:
            size = ftp.size(remote_filename)
        except ftplib.error_perm:
            size = None  # بعضی سرورها SIZE ندارند؛ با فهرست بررسی می‌شود
        if size is None:
            if remote_filename not in [Path(n).name for n in ftp.nlst()]:
                raise RemoteBackupError("فایل بعد از آپلود روی FTP پیدا نشد")
        elif int(size) != expected_size:
            raise RemoteBackupError(f"حجم فایل روی FTP ({size} بایت) با فایل اصلی ({expected_size} بایت) برابر نیست")
        if expected_sha256:
            h = hashlib.sha256()
            ftp.retrbinary(f"RETR {remote_filename}", h.update, blocksize=1 << 20)
            if h.hexdigest() != expected_sha256:
                raise RemoteBackupError("هش فایل خوانده‌شده از FTP با فایل اصلی نمی‌خواند — فایل سالم نرسیده است")
    except ftplib.all_errors as e:
        raise RemoteBackupError(f"بررسی فایل روی FTP ناموفق بود: {e}") from e
    finally:
        try:
            ftp.quit()
        except Exception:  # noqa: BLE001
            ftp.close()


def list_ftp_backup_filenames(
    *, host: str, port: int, username: str, password: str, path: str | None, use_tls: bool
) -> list[str]:
    """خروجی: نام فایل‌های بکاپ پرتال موجود در مسیر FTP."""
    ftp = _connect_ftp(host, port, username, password, use_tls)
    try:
        _ftp_ensure_path(ftp, path)
        names = ftp.nlst()
    except ftplib.all_errors as e:
        raise RemoteBackupError(f"دریافت فهرست فایل‌های FTP ناموفق بود: {e}") from e
    finally:
        try:
            ftp.quit()
        except Exception:  # noqa: BLE001
            ftp.close()
    # nlst ممکن است مسیر کامل یا فقط نام برگرداند - فقط بخش نام فایل را نگه می‌داریم
    return [Path(n).name for n in names if BACKUP_FILENAME_PATTERN.fullmatch(Path(n).name)]


def delete_ftp_file(
    filename: str, *, host: str, port: int, username: str, password: str, path: str | None, use_tls: bool
) -> None:
    """یک فایل را از مسیر FTP حذف می‌کند. خطا: RemoteBackupError."""
    ftp = _connect_ftp(host, port, username, password, use_tls)
    try:
        _ftp_ensure_path(ftp, path)
        ftp.delete(filename)
    except ftplib.all_errors as e:
        raise RemoteBackupError(f"حذف فایل FTP ناموفق بود: {e}") from e
    finally:
        try:
            ftp.quit()
        except Exception:  # noqa: BLE001
            ftp.close()


def apply_ftp_retention(
    *,
    host: str,
    port: int,
    username: str,
    password: str,
    path: str | None,
    use_tls: bool,
    mode: str,
    retention_count: int,
    retention_days: int,
    eligible: dict[str, datetime],
    current: str,
) -> int:
    """بکاپ‌های اضافی/قدیمی روی FTP را طبق سیاست نگهداری حذف می‌کند. خروجی: تعداد حذف‌شده."""
    filenames = list_ftp_backup_filenames(
        host=host, port=port, username=username, password=password, path=path, use_tls=use_tls
    )
    to_delete = _files_to_delete_for_retention(
        filenames, eligible=eligible, current=current, mode=mode, retention_count=retention_count, retention_days=retention_days
    )
    for name in to_delete:
        delete_ftp_file(name, host=host, port=port, username=username, password=password, path=path, use_tls=use_tls)
    return len(to_delete)
