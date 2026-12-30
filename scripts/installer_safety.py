"""Run only from the pinned installer, never from an HTTP endpoint."""

import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import time

TEMP = re.compile(r"\.(source|staging)\.[a-zA-Z0-9]{8}")
TAG = "user.faipco.build.v1"
MIN_AGE = 86400


def credentials(root):
    # Use the same settings and credential inventory as this installation's backend.
    sys.path.insert(0, str(root / "backend"))
    from dotenv import dotenv_values
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    from app.core.config import get_settings
    from app.core.stored_credentials import validate_credentials, CredentialMismatch

    env = dotenv_values(root / "backend/.env")
    cfg = get_settings()
    for name in ("DB_CREDENTIALS_ENCRYPTION_KEY", "DATABASE_URL"):
        if not env.get(name) or env[name] != getattr(cfg, name):
            raise ValueError("configuration mismatch")
    url = make_url(cfg.DATABASE_URL).set(drivername="postgresql+psycopg2")
    engine = create_engine(url, hide_parameters=True, connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as conn:
            conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            conn.execute(text("SET LOCAL statement_timeout = '10s'"))
            # Fresh databases have no Alembic table until the first upgrade.
            if (root / "frontend/dist/version.json").exists() and not conn.scalar(
                text("SELECT to_regclass('public.alembic_version') IS NOT NULL")
            ):
                raise RuntimeError("no installed portal schema")
            validate_credentials(conn, cfg.DB_CREDENTIALS_ENCRYPTION_KEY)
    except CredentialMismatch:
        sys.exit(
            "Stored credential unreadable. Check the original portal key and database. Nothing rewritten."
        )
    finally:
        engine.dispose()
    print("[FAIPCO-DEPLOY] credentials=readable mode=read_only")


def _identity(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise ValueError("unexpected build owner or mode")
    return [path.name, info.st_dev, info.st_ino]


def mark(path, owner):
    if not TEMP.fullmatch(path.name):
        raise ValueError("unexpected directory")
    record = [*_identity(path), owner, int(time.time())]
    os.setxattr(path, TAG, json.dumps(record).encode(), flags=os.XATTR_CREATE, follow_symlinks=False)


def _orphan(path, now):
    identity = _identity(path)
    tag = json.loads(os.getxattr(path, TAG, follow_symlinks=False))
    if not isinstance(tag, list) or len(tag) != 5 or tag[:3] != identity:
        return False
    pid, created = tag[3:]
    if type(pid) is not int or not 1 < pid < 2**31 or type(created) is not int or created <= 0:
        return False
    if now - max(created, path.lstat().st_mtime) < MIN_AGE:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def workspace(root):
    # Older installs legitimately have www-data:0755 releases. Do not chown
    # published content or let its owner supply a cleanup target.
    frontend = root / "frontend"
    releases = frontend / "releases"
    if frontend.is_symlink() or releases.is_symlink():
        raise ValueError("unexpected release location")
    area = releases / ".faipco-build"
    area.mkdir(mode=0o700, exist_ok=True)
    _identity(area)
    if area.lstat().st_mode & 0o077:
        raise ValueError("non-private workspace")
    return area


def prune(root, lock_fd, lock_path):
    if not os.path.samestat(os.fstat(lock_fd), lock_path.stat()) or not shutil.rmtree.avoids_symlink_attacks:
        raise RuntimeError("unsafe cleanup context")
    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    frontend = root / "frontend"
    releases = workspace(root)
    # Pin the parent even if a different process renames it. Do not traverse mounts.
    mounts = [
        re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), row.split()[4])
        for row in Path("/proc/self/mountinfo").read_text().splitlines()
    ]
    live = (frontend / "dist").resolve()
    removed = skipped = 0
    now = time.time()
    fd = os.open(releases, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        opened = os.fstat(fd)
        if (
            not os.path.samestat(opened, releases.lstat())
            or opened.st_uid != os.geteuid()
            or opened.st_mode & 0o077
        ):
            raise ValueError("workspace changed")
        parent = Path(f"/proc/self/fd/{fd}")
        for name in os.listdir(fd):
            if not TEMP.fullmatch(name):
                continue
            path = parent / name
            absolute = releases / name
            try:
                if (
                    live == absolute
                    or absolute in live.parents
                    or any(m == str(absolute) or m.startswith(str(absolute) + "/") for m in mounts)
                    or not _orphan(path, now)
                ):
                    skipped += 1
                    continue
                shutil.rmtree(path)
                removed += 1
            except (OSError, ValueError, TypeError):
                skipped += 1
    finally:
        os.close(fd)
    print(f"[FAIPCO-DEPLOY] temporary_removed={removed} temporary_preserved={skipped}")


if __name__ == "__main__":
    try:
        command, directory = sys.argv[1:3]
        root = Path(directory).resolve(strict=True)
        if command == "credentials":
            credentials(root)
        elif command == "prepare":
            workspace(root)
        elif command == "mark":
            mark(workspace(root) / Path(sys.argv[3]).name, int(sys.argv[4]))
        elif command == "prune":
            prune(root, 9, Path("/run/lock/faipco-install.lock"))
        else:
            raise ValueError("unknown check")
    except Exception as exc:
        # Never pass SQL, connection strings or settings validation details into the panel.
        sys.exit(f"Installer check unavailable ({type(exc).__name__})")
