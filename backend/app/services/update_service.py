"""
سرویس بررسی و اعمال آپدیت از پنل، و اجرای بررسی‌های سلامت (check.sh):

۱. check_for_update(): فقط می‌پرسد «آخرین نسخه منتشرشده در GitHub چیست؟»
   و با نسخه فعلی مقایسه می‌کند. کاملاً Read-Only، بدون هیچ اثری روی سرور.
   این تنها بخشی از کل برنامه است که به اینترنت وابسته است — و کاملاً
   اختیاری/غیرمسدودکننده: اگر GitHub در دسترس نبود، فقط پیام مناسب
   برمی‌گردد، هیچ بخش دیگری از برنامه تحت تأثیر قرار نمی‌گیرد.

۲. schedule_update()/get_update_status(): همان الگوی Restore دیتابیس
   (systemd-run تا فرآیند هنگام Restart سرویس faipco-backend توسط install.sh
   همراه Cgroup سرویس کشته نشود). به‌جای یک اسکریپت دست‌ساز، مستقیماً همان
   install.sh روی سرور اجرا می‌شود — یعنی این قابلیت عملاً معادل اجرای دستی
   sudo bash install.sh از طریق SSH است، فقط از پنل. این یک تصمیم آگاهانه
   و پذیرفته‌شده است (نه یک محدودیت امنیتی سبک‌تر) — چون این عملیات همان
   قدرت کامل نصب/آپدیت (نصب پکیج سیستمی، تغییر تنظیمات Nginx/سیستم‌عامل)
   را از راه دور در اختیار می‌گذارد، فقط پشت همان مجوز Admin کامل که
   برای Backup/Restore هم لازم است.

۳. schedule_checks()/get_check_status(): اجرای scripts/check.sh --log در
   پس‌زمینه و خواندن نتیجه از /var/log/faipco-check.log.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import subprocess
import secrets
import tempfile
from pathlib import Path

from dotenv import dotenv_values


from app.core.config import get_settings


class UpdateError(Exception):
    """خطای قابل‌نمایش به کاربر در راه‌اندازی آپدیت یا بررسی سلامت."""
    pass


_UPDATE_LOG_PATH = Path("/var/log/faipco-install.log")  # لاگی که install.sh به آن Append می‌کند
_CHECK_RECEIPT = Path("/run/faipco-panel-check")
_UPDATE_OFFSET_MARKER = Path("/tmp/faipco-update-log-offset")  # اندازه لاگ در لحظه شروع آپدیت فعلی

UPDATE_CONFIRMATION_PHRASE = "UPDATE"  # عبارتی که کاربر باید برای تأیید آپدیت بفرستد


PROJECT = Path(__file__).resolve().parents[3]


def active_release():
    settings = get_settings()
    try:
        data = json.loads((PROJECT / "frontend/dist/deployment.json").read_text())
        version, commit = data["version"], data["commit"]
    except (OSError, KeyError, ValueError, TypeError):
        if settings.APP_COMMIT:
            return "unknown", ""  # Runtime settings alone cannot prove frontend activation.
        version = settings.APP_VERSION
        commit = _legacy_commit(version) if isinstance(version, str) else ""
    if isinstance(version, str) and (
        re.fullmatch(r"[a-fA-F0-9]{7,40}", version) or version == "untagged"
    ):
        if isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit):
            try:
                version = subprocess.check_output(
                    ["git", "-c", f"safe.directory={PROJECT}", "-C", str(PROJECT),
                     "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*",
                     "--match", "[0-9]*", commit],
                    text=True, stderr=subprocess.DEVNULL, timeout=5,
                ).strip()
            except (OSError, subprocess.SubprocessError):
                version = "untagged"
        else:
            version = "untagged"
    return version, commit


def _signature(channel, ref, sha):
    data = json.dumps([channel, ref, sha]).encode()
    return hmac.new(get_settings().SECRET_KEY.encode(), b"release-target-v1:" + data, hashlib.sha256).hexdigest()


def _resolve(installed_commit):
    settings = get_settings()
    remote = f"https://github.com/{settings.GITHUB_REPO}.git"
    if (PROJECT / ".git").exists():
        remote = subprocess.check_output(["git", "-c", f"safe.directory={PROJECT}", "-C", str(PROJECT),
                                          "remote", "get-url", "origin"], text=True, timeout=5).strip()
    args = ["/bin/bash", str(PROJECT / "install.sh"), "--resolve-update",
            settings.UPDATE_CHANNEL, remote, settings.UPDATE_BRANCH]
    if settings.UPDATE_CHANNEL == "branch" and re.fullmatch(r"[0-9a-f]{40}", installed_commit or ""):
        args.append(installed_commit)
    output = subprocess.check_output(args,
                                     text=True, timeout=40, stderr=subprocess.DEVNULL)
    ref, sha, *tag = output.strip().split()
    return ref, sha, tag[0] if tag else None


def _legacy_commit(version: str) -> str:
    """Resolve the version recorded by older installers using local Git objects."""
    if version in ("", "unknown", "dev") or not (PROJECT / ".git").exists():
        return ""
    described = re.fullmatch(r".+-[0-9]+-g([0-9a-f]{4,40})", version)
    if described:
        revision = described.group(1)
    elif re.fullmatch(r"[0-9a-f]{4,40}", version):
        revision = version
    elif re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/-]*", version):
        revision = f"refs/tags/{version}"
    else:
        return ""
    try:
        sha = subprocess.check_output(
            ["git", "-c", f"safe.directory={PROJECT}", "-C", str(PROJECT),
             "rev-parse", "--verify", f"{revision}^{{commit}}"],
            text=True, stderr=subprocess.DEVNULL, timeout=5,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else ""


async def check_for_update() -> dict:
    settings = get_settings()
    version, commit = await asyncio.to_thread(active_release)
    channel = settings.UPDATE_CHANNEL
    result = dict(checked=False, current_version=version, current_commit=commit,
                  update_channel=channel, latest_version=None, has_update=False, release_url=None)
    try:
        ref, sha, installed_tag = await asyncio.to_thread(_resolve, commit)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {**result, "error": "دریافت یا تأیید نسخهٔ منتشرشده از مخزن ممکن نشد."}
    if not commit and not settings.APP_COMMIT and isinstance(version, str):
        commit = await asyncio.to_thread(_legacy_commit, version)
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        return {**result, "error": "تشخیص کامیت نسخهٔ نصب‌شده ممکن نشد."}
    return {**result, "checked": True, "current_version": installed_tag or version, "current_commit": commit,
            "latest_version": ref if channel == "tag" else f"{ref} · {sha[:12]}",
            "has_update": sha != commit,
            "release_url": f"https://github.com/{settings.GITHUB_REPO}/releases/tag/{ref}" if channel == "tag" else None,
            "target_ref": ref, "target_commit": sha, "signature": _signature(channel, ref, sha)}


CONFIRMATIONS = {"auto": UPDATE_CONFIRMATION_PHRASE, "check": "CHECK", "repair": "REPAIR", "force": "FORCE"}


def local_maintenance_target():
    settings = get_settings()
    sha = settings.APP_COMMIT
    if not re.fullmatch("[0-9a-f]{40}", sha or ""):
        return None
    return dict(target_ref="local", target_commit=sha,
                signature=_signature("local:" + settings.UPDATE_CHANNEL, "local", sha))


def schedule_update(confirm_phrase: str, target_ref: str, target_commit: str, signature: str,
                    mode: str = "auto") -> str:
    """
    ورودی: عبارت تأیید. اجرای install.sh را در پس‌زمینه (systemd-run، root) راه‌اندازی می‌کند و منتظر اتمام نمی‌ماند.
    خطا: UpdateError برای عبارت اشتباه، نبود install.sh یا شکست راه‌اندازی.
    """
    if mode not in CONFIRMATIONS or confirm_phrase != CONFIRMATIONS[mode]:
        raise UpdateError("حالت اجرا یا عبارت تأیید صحیح نیست.")
    if mode in ("repair", "check") and (target_ref != "local" or target_commit != get_settings().APP_COMMIT):
        raise UpdateError("نسخهٔ محلی تغییر کرده است. صفحه را بازخوانی کنید.")
    run_id = secrets.token_hex(16)

    channel = get_settings().UPDATE_CHANNEL
    scope = "local:" + channel if mode in ("repair", "check") else channel
    if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/-]{0,254}", target_ref)
            or not re.fullmatch("[0-9a-f]{40}", target_commit)
            or not re.fullmatch("[0-9a-f]{64}", signature)
            or not hmac.compare_digest(signature, _signature(scope, target_ref, target_commit))):
        raise UpdateError("مقصد تأیید نشد. نسخه را دوباره بررسی کنید.")

    install_dir = Path(__file__).resolve().parent.parent.parent.parent  # ریشه پروژه
    # The updater starts in a new systemd unit. Verify that the key it
    # will read from disk still matches the key used by this worker.
    env_key = dotenv_values(install_dir / "backend/.env").get("DB_CREDENTIALS_ENCRYPTION_KEY")
    if env_key != get_settings().DB_CREDENTIALS_ENCRYPTION_KEY:
        raise UpdateError("کلید رمزنگاری فایل تنظیمات با سرویس فعال یکسان نیست. آپدیت شروع نشد.")

    install_script = install_dir / "install.sh"
    if not install_script.exists():
        raise UpdateError(f"فایل install.sh پیدا نشد: {install_script}")

    # قبل از شروع، اندازه فعلی لاگ را ثبت می‌کنیم — چون install.sh هربار به
    # همان فایل لاگ Append می‌کند (نه از نو می‌سازد)، بدون این علامت‌گذاری
    # get_update_status() ممکن است پیام موفقیت یک اجرای قبلی را با همین
    # اجرا اشتباه بگیرد.
    current_size = _UPDATE_LOG_PATH.stat().st_size if mode != "check" and _UPDATE_LOG_PATH.exists() else 0


    # همان الگوی schedule_restore (backup_service.py): اجرای install.sh در یک
    # Unit مستقل systemd به‌عنوان root، تا با Restart سرویس faipco-backend کشته نشود.
    # --setenv=HOME=/root لازم است چون Unit موقت systemd-run متغیر HOME ندارد و
    # «git config --global» در install.sh بدون آن با خطای "$HOME not set" متوقف می‌شود.
    result = subprocess.run(
        [
            "sudo",
            "-n",
            "/usr/bin/systemd-run",
            "--unit=faipco-update",
            "--collect",
            "--setenv=HOME=/root",
            "/bin/bash",
            str(install_script),
            "--panel-target", channel, target_ref, target_commit, mode, run_id,
        ],
        capture_output=True,
        timeout=15,
    )
    if result.returncode != 0:
        raise UpdateError("شروع عملیات تأیید نشد. وضعیت اجرای قبلی را پیش از تلاش مجدد بررسی کنید.")

    # Publish a complete cursor only after systemd accepts this job. An older
    # browser keeps polling without an id, while new callers pin their own id.
    try:
        with tempfile.NamedTemporaryFile("w", dir=_UPDATE_OFFSET_MARKER.parent, delete=False) as f:
            json.dump([current_size, run_id, mode, target_commit], f)
        Path(f.name).replace(_UPDATE_OFFSET_MARKER)
    except OSError as exc:
        raise UpdateError("عملیات شروع شد ولی ثبت شناسه ممکن نشد. پیش از تلاش مجدد وضعیت سرور را بررسی کنید.") from exc
    return run_id


_CHECK_LOG_PATH = Path("/var/log/faipco-check.log")  # خروجی check.sh --log


def schedule_checks() -> None:
    """
    اجرای «بررسی‌های سلامت پروژه» (scripts/check.sh --log) از پنل، با همان الگوی آپدیت: یک Scope مستقل systemd به‌عنوان root
    (تست Migration به ساخت دیتابیس موقت با کاربر postgres نیاز دارد)؛ مجوزش
    در sudoers (install.sh) است. خروجی در /var/log/faipco-check.log.
    فقط می‌خواند/تست می‌کند - هیچ چیزی در پروژه یا دیتابیس واقعی تغییر نمی‌دهد.
    خطا: UpdateError اگر اسکریپت نباشد، بررسی دیگری در حال اجرا باشد یا راه‌اندازی شکست بخورد.
    """
    install_dir = Path(__file__).resolve().parent.parent.parent.parent
    script = install_dir / "scripts" / "check.sh"
    if not script.exists():
        raise UpdateError(f"اسکریپت بررسی پیدا نشد: {script}")
    if get_check_status()["is_running"]:
        raise UpdateError("یک بررسی هنوز در حال اجراست.")
    # راه‌اندازی check.sh در Unit موقت faipco-check (بدون انتظار برای اتمام)
    result = subprocess.run(
        [
            "sudo",
            "-n",
            "/usr/bin/systemd-run",
            "--unit=faipco-check",
            "--collect",
            "--setenv=HOME=/root",
            "/bin/bash",
            str(script),
            "--log",
        ],
        capture_output=True,
        timeout=15,
    )
    if result.returncode != 0:
        raise UpdateError(
            "راه‌اندازی بررسی ناموفق بود (احتمالاً قانون sudoers هنوز اضافه نشده - یک بار آپدیت از پنل "
            "یا اجرای install.sh آن را اضافه می‌کند): "
            f"{result.stderr.decode(errors='ignore')[:500]}"
        )


def get_check_status() -> dict:
    """
    وضعیت آخرین بررسی سلامت را از لاگ و systemctl می‌خواند.
    خروجی: dict با log، is_running، is_passed، is_failed.
    """
    log_content = ""
    if _CHECK_LOG_PATH.exists():
        try:
            log_content = _CHECK_LOG_PATH.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            log_content = ""
    # آیا Unit موقت faipco-check هنوز در حال اجراست
    is_unit_active = False
    try:
        result = subprocess.run(["systemctl", "is-active", "faipco-check"], capture_output=True, timeout=5)
        is_unit_active = result.stdout.decode().strip() in {"active", "activating"}
    except Exception:
        pass
    # نتیجه نهایی از خط RESULT در لاگ تشخیص داده می‌شود
    is_passed = "[CHECK] RESULT: PASS" in log_content
    is_failed = "[CHECK] RESULT: FAIL" in log_content
    # پروسه تمام شده ولی خط نتیجه در لاگ نیست (کشته شده/قطع شده) → شکست، نه «در حال اجرا» تا ابد
    if log_content and not is_unit_active and not is_passed and not is_failed:
        is_failed = True
        log_content += "\n[CHECK] RESULT: FAIL (بررسی بدون خط نتیجه پایان یافت - لاگ ناقص)"
    return {
        "log": log_content,
        "is_running": is_unit_active,
        "is_passed": is_passed,
        "is_failed": is_failed,
    }


# Reporting is advisory. Completion still requires the existing result and unit checks.
_REPORT_FIELDS = {
    "kind": "checked|installed|updated|unchanged|reapplied|repaired|recovered|forced|failed",
    "mode": "auto|force|repair|check",
    "previous": "na|[0-9a-f]{40}",
    "target": "na|[0-9a-f]{40}",
    "system": "skipped|attempted|reused|apt",
    "python": "skipped|attempted|reused|pip|reinstalled",
    "node": "skipped|attempted|cached|clean",
    "build": "skipped|attempted|validated",
    "migration": "skipped|attempted|verified|unchanged|upgraded",
    "restart": "skipped|attempted|done",
    "started": "none|faipco-backend|nginx|both",
    "ready": r"na|unavailable|[0-9]{1,14}\.[0-9]{2}",
    "seconds": r"unavailable|[0-9]{1,14}\.[0-9]{2}",
    "scope": "full|target_only",
    "warnings": "[a-z,]{1,140}",
    "phase": "selection|disk_check|credentials|checkout|direct_ssl|prerequisites|frontend_build|"
             "backend_setup|schema_check|migration|metadata|services|activation|verification",
    "part": "[a-z0-9_]{1,40}",
    "exit": "[0-9]{1,3}",
    "at": "[0-9]{1,11}",
    "activation": "skipped|attempted|activated",
}
_WARNING_CODES = set("tls routes apk cleanup branding broadcast evidence proxy firewall installer sudoers".split())
_PARTS = set("""none unknown bootstrap source handoff target_setup 1_prerequisites 2_frontend checkout
storage_database 3_backend 4_environment 5_preflight 5b_frontend pre_schema 6_migrations metadata
7_services 8_security activation finalization disk_before source_selection credentials_before existing_release
swap packages ssl node stage_source temporary_cleanup prepare_source npm_ci vite_pwa validate_assets
storage postgresql python database disk_pre_schema credentials_pre_schema schema_before alembic schema_after
apk systemd unit_file ownership sudoers daemon_reload enable restart nginx roles firewall health services_before
activate_assets branding verify_release services_after release_event""".split())


def install_report(log: str) -> dict | None:
    """Accept only a complete, paired report from the last run, never an arbitrary log line."""
    records = []
    for line in log.splitlines():
        if "Starting FAIPCO Portal installer..." in line or line.startswith(("[FAIPCO-RUN] start", "[FAIPCO-RUN] begin ")):
            records.clear()
        if line.startswith(("[FAIPCO-REPORT] ", "[FAIPCO-RESULT] ")):
            records.append(line)
    if len(records) != 2:
        return None
    raw, terminal = records[-2:]
    if not raw.startswith("[FAIPCO-REPORT] v1 ") or len(raw) > 600:
        return None
    values = raw.split(" ")[2:]
    if len(values) != len(_REPORT_FIELDS):
        return None
    data = dict(zip(_REPORT_FIELDS, values))
    if any(not re.fullmatch(pattern, data[key]) for key, pattern in _REPORT_FIELDS.items()):
        return None
    warnings = [] if data["warnings"] == "none" else data["warnings"].split(",")
    if set(warnings) - _WARNING_CODES or data["part"] not in _PARTS:
        return None
    if data["kind"] == "failed":
        if data["exit"] == "0" or not re.fullmatch(
            r"\[FAIPCO-RESULT\] Install failed at line [0-9]+ \(exit code: "
            + data["exit"] + r"\)\. phase=" + data["phase"], terminal
        ):
            return None
    else:
        if data["exit"] != "0" or data["part"] != "none" or data["target"] == "na":
            return None
        kind = data["kind"]
        if kind == "checked":
            if data["mode"] != "check" or terminal != "[FAIPCO-RESULT] Local check passed":
                return None
        elif data["mode"] == "check" or terminal not in (
            "[FAIPCO-RESULT] FAIPCO Portal installed successfully",
            "[FAIPCO-RESULT] FAIPCO Portal updated successfully",
        ):
            return None
        if terminal.endswith("installed successfully") and kind not in ("installed", "forced"):
            return None
        if kind == "installed" and not terminal.endswith("installed successfully"):
            return None
        if kind in ("installed", "updated", "reapplied", "repaired", "forced") and (
            data["build"] != "validated" or data["activation"] != "activated"
        ):
            return None
        if kind == "recovered" and (data["started"] == "none" or data["restart"] != "skipped"):
            return None
        if data["mode"] == "repair" and kind not in ("recovered", "repaired", "unchanged"):
            return None
        if (kind == "forced") != (data["mode"] == "force"):
            return None
        if kind in ("recovered", "repaired") and data["mode"] != "repair":
            return None
        if kind in ("checked", "unchanged") and (
            data["previous"] != data["target"] or data["started"] != "none"
            or any(data[k] != "skipped" for k in ("system", "python", "node", "build", "migration", "restart", "activation"))
        ):
            return None
    return {**data, "warnings": warnings}


def last_install_report() -> dict | None:
    # SSH and panel share the installer log. This is history, never a polling result.
    try:
        with _UPDATE_LOG_PATH.open("rb") as stream:
            stream.seek(max(0, stream.seek(0, 2) - 65536))
            tail = stream.read(65536).decode("utf-8", errors="replace")
            # A torn last line of the previous run must not obscure the next
            # SSH boundary. This fallback applies only to history, never polling.
            starts = list(re.finditer(r"(?m)(?:\[FAIPCO-RUN\] start|^\[FAIPCO-RUN\] begin .*)$", tail))
            if starts and " begin " in starts[-1][0]:
                fields = starts[-1][0].split()
                if len(fields) != 5:
                    return None
                _, _, ident, mode, sha = fields
                if not re.fullmatch("[a-f0-9]{32}", ident) or not re.fullmatch("[a-f0-9]{40}", sha):
                    return None
                body, closed = _panel_segment(tail, ident, mode, sha)
                report = install_report(body) if closed else None
                if report and report["target"] in (sha, "na") and report["mode"] == mode:
                    return {**report, "origin": "panel", "run_id": ident}
                return None
            report = install_report(tail[starts[-1].end():] if starts else tail)
            if report and starts:
                return {**report, "origin": "terminal"}
            return report
    except OSError:
        return None


def _panel_segment(log, run_id, mode, sha):
    begin = f"[FAIPCO-RUN] begin {run_id} {mode} {sha}"
    end = f"[FAIPCO-RUN] end {run_id}"
    lines = log.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line == begin + "\n"]
    if len(starts) != 1:
        return "", False
    body = []
    for line in lines[starts[0]+1:]:
        if line.startswith("[FAIPCO-RUN] "):
            return "".join(body), line == end + "\n"
        if "Starting FAIPCO Portal installer..." in line and any("Starting FAIPCO Portal installer..." in x for x in body):
            break
        body.append(line)
    return "".join(body), False


def _legacy_segment(log):
    # r29 offsets can span subsequent SSH invocations. Never borrow their result.
    body = []
    started = False
    for line in log.splitlines(keepends=True):
        if line.startswith("[FAIPCO-RUN] "):
            break
        if "Starting FAIPCO Portal installer..." in line:
            if started or any(x.startswith("[FAIPCO-RESULT]") for x in body):
                break
            started = True
        body.append(line)
    return "".join(body)


def get_update_status(run_id: str = "") -> dict:
    """
    وضعیت آپدیت جاری را از بخش جدید لاگ install.sh و systemctl می‌خواند.
    خروجی: dict با log، is_running، is_finished، is_failed.
    """
    unknown = dict(log="", is_running=False, is_finished=False, is_failed=False, is_unknown=True, report=None)
    if not _UPDATE_OFFSET_MARKER.exists():
        return unknown
    try:
        cursor = json.loads(_UPDATE_OFFSET_MARKER.read_text(encoding="utf-8"))
        legacy = type(cursor) is int
        path = _UPDATE_LOG_PATH
        if legacy:
            if run_id:
                return unknown
            offset = cursor
        else:
            offset, expected, mode, sha = cursor
            if (not re.fullmatch("[0-9a-f]{32}", expected) or mode not in CONFIRMATIONS
                    or not re.fullmatch("[0-9a-f]{40}", sha) or (run_id and run_id != expected)):
                return unknown
            if mode == "check":
                path = _CHECK_RECEIPT
        log_content = ""
        if path.exists():
            with path.open("rb") as f:
                if type(offset) is not int or not 0 <= offset <= f.seek(0, 2):
                    return unknown
                f.seek(offset)
                log_content = f.read().decode("utf-8", errors="replace")
        if legacy:
            log_content = _legacy_segment(log_content)
        else:
            log_content, closed = _panel_segment(log_content, expected, mode, sha)
    except (OSError, ValueError, TypeError):
        return unknown

    # آیا Unit موقت faipco-update هنوز در حال اجراست
    is_unit_active = False
    unit_state = ""  # خالی = وضعیت معلوم نشد
    try:
        result = subprocess.run(
            ["systemctl", "is-active", "faipco-update"],
            capture_output=True,
            timeout=5,
        )
        unit_state = result.stdout.decode().strip()
        is_unit_active = unit_state in ("active", "activating", "reloading")
    except Exception:
        pass

    # Only the installer writes a terminal marker. A package log or the
    # decorative summary can contain the same words before the last check.
    terminal = [line for line in log_content.splitlines() if line.startswith("[FAIPCO-RESULT] ")]
    failure = next((line for line in reversed(terminal)
                    if line.startswith("[FAIPCO-RESULT] Install failed at line ")), "")
    phase = re.search(r" phase=([a-z_]+)$", failure)
    is_failed = bool(failure) or unit_state == "failed"
    is_finished = not is_failed and not is_unit_active and len(terminal) == 1 and terminal[0] in {
        "[FAIPCO-RESULT] FAIPCO Portal updated successfully",
        "[FAIPCO-RESULT] FAIPCO Portal installed successfully",
    }
    is_unknown = not is_finished and not is_failed and unit_state in ("inactive", "unknown")
    report = install_report(log_content) if (is_finished or is_failed) and len(terminal) == 1 else None
    if report and (report["kind"] == "failed") != is_failed:
        report = None
    if not legacy:
        if is_unit_active:
            return {**unknown, "run_id": expected, "log": log_content, "is_running": True, "is_unknown": False}
        if not closed or len(terminal) != 1 or unit_state not in ("inactive", "unknown", "failed") or (
            sum(line.startswith("[FAIPCO-REPORT]") for line in log_content.splitlines()) != 1
        ):
            return {**unknown, "run_id": expected, "log": log_content}
        report = install_report(log_content)
        if (not report or report["mode"] != mode or report["target"] not in (sha, "na")
                or (report["kind"] == "failed") != is_failed
                or (not is_failed and report["target"] != sha)):
            return {**unknown, "run_id": expected, "log": log_content}
        report = {**report, "origin": "panel", "run_id": expected}
        is_finished = not is_failed
        is_unknown = False
    return {
        "run_id": None if legacy else expected,
        "report": report,
        "log": log_content,
        "is_running": not (is_finished or is_failed or is_unknown),
        "is_finished": is_finished,
        "is_failed": is_failed,
        "is_unknown": is_unknown,
        "failed_phase": phase.group(1) if phase else None,
    }
