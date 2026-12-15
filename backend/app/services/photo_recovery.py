"""Review duplicate employee photos after restoring a storage archive. Never unlink."""
import asyncio
import hashlib
import re
import tempfile
from pathlib import Path

from sqlalchemy import text

from app.services import file_store as fs
from app.services.storage_migration import inventory


def _hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def review(refs, photos, expected=None):
    root = fs.root()
    current = root / "employees"
    before = root.with_name(root.name + "-before-restore")
    original = before / "employees"
    if (before.is_symlink() or original.is_symlink() or current.is_symlink()
            or not original.is_dir() or not current.is_dir()):
        raise ValueError("Expected two real employee directories including storage-before-restore/employees")
    active = {}
    for key in photos:
        path = fs.safe_path(key)
        if not path.is_file() or _hash(path) != refs[key]["sha256"]:
            raise ValueError("Active photos must pass audit first")
        active.setdefault((path.parent, refs[key]["sha256"]), []).append(path)
    candidates = []
    count = 0
    for path in current.rglob("*"):
        if path.is_symlink():
            raise ValueError("Unexpected symbolic link")
        if not path.is_file():
            continue
        key = path.relative_to(root).as_posix()
        if key in refs:
            continue
        count += 1
        if not re.fullmatch(r"(photo|request)(-[0-9]+)?-[0-9a-f]{32}[.][a-z0-9]+", path.name):
            continue
        fs.safe_path(key)
        prior = before / key
        if prior.parent.is_symlink() or prior.is_symlink() or not prior.is_file():
            continue
        digest = _hash(path)
        live = active.get((path.parent, digest), [])
        if len(live) == 1 and _hash(prior) == digest and not (before / live[0].relative_to(root)).exists():
            candidates.append((path, live[0], prior, digest))
    report = dict(unlinked=count, matched=len(candidates), unmatched=count-len(candidates),
                  bytes=sum(p.stat().st_size for p, *_ in candidates))
    if expected is None:
        return report
    if expected <= 0 or expected != count or count != len(candidates):
        raise ValueError("Counts changed or ambiguous files found. No files moved.")
    dest = Path(tempfile.mkdtemp(prefix="photo-review-", dir=root.parent))
    for path, live, prior, digest in candidates:
        if any(p.is_symlink() or _hash(p) != digest for p in (path, live, prior)):
            raise ValueError(f"Files changed. Check partial move in {dest}")
        target = dest / path.relative_to(root)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.rename(target)
    return dict(report, moved=len(candidates), directory=str(dest))


async def run(db, expected=None):
    if expected is None:
        await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    else:
        if not await db.scalar(text("SELECT pg_try_advisory_xact_lock(875312004)")):
            raise ValueError("Storage busy")
        await db.execute(text("LOCK TABLE employees,profile_photo_requests IN SHARE MODE NOWAIT"))
        if await db.scalar(text("SELECT EXISTS(SELECT FROM storage_releases WHERE module='employees')")):
            raise ValueError("Pending photo removals")
    refs = await inventory(db)
    photos = {fs.metadata(ref, "employees")["key"] for ref in
              (await db.execute(text("SELECT file_ref FROM employees WHERE file_ref IS NOT NULL"))).scalars()}
    return await asyncio.to_thread(review, refs, photos, expected)
