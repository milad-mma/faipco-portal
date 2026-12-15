"""Commit-driven deletion for immutable storage objects. Never sweep the disk."""
import asyncio
import contextlib
import hashlib
import logging
import os
import re

import asyncpg
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.services import file_store as fs
from app.services.storage_migration import SOURCES

log = logging.getLogger("faipco.storage.release")
CHANNEL = "faipco_storage_release"
BATCH = 32


def unlink_verified(item):
    key = item["key"]
    if re.fullmatch(r"automation/quarantine/[0-9a-f]{32}", key):
        from pathlib import Path
        base = Path(get_settings().OA_STORAGE_DIR).resolve() / "quarantine"
        path = base / key.split("/")[-1]
        if base.is_symlink() or path.is_symlink():
            raise ValueError("Unsafe quarantine path")
    else:
        path = fs.safe_path(key)
    try:
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            if stat.st_size != item["size"] or hashlib.file_digest(stream, "sha256").hexdigest() != item["sha256"]:
                raise ValueError("File changed after reference was removed")
            if not os.path.samestat(stat, path.lstat()):
                raise ValueError("Path changed during deletion")
            path.unlink()
    except FileNotFoundError:
        pass  # A crash after unlink and before queue commit is safe to retry.


async def referenced(conn, module, key):
    # All refs are generated with file_store.reference. Compare the key, not
    # the whole JSON, including staged branding and both photo request fields.
    if module == "automation":
        return await conn.fetchval(
            "SELECT EXISTS(SELECT FROM oa_files WHERE storage_key=$1)", key.removeprefix("automation/")
        )
    if module == "branding":
        return await conn.fetchval(
            "SELECT EXISTS(SELECT FROM system_settings WHERE strpos(value,$1)>0)", key
        )
    queries = [
        f"SELECT 1 FROM {table} WHERE strpos({col},$1)>0"
        for table, _, col, group, *_ in SOURCES if group == module
    ]
    if not queries:
        raise ValueError("Unexpected module")
    return await conn.fetchval("SELECT EXISTS(" + " UNION ALL ".join(queries) + ")", key)


async def release_one(conn, module, ref):
    if module == "recruitment":
        # Recruitment stores random names only, without size or digest.
        if not re.fullmatch(r"[0-9a-f]{48}[.]pdf", ref):
            raise ValueError("Invalid attachment name")
        shared = await conn.fetchval(
            """SELECT EXISTS(SELECT FROM career_applications
               WHERE details->>'_resume_file'=$1 OR strpos((details->'_files')::text,$1)>0)""", ref
        )
        if not shared:
            path = fs.safe_path("recruitment/" + ref)
            await asyncio.to_thread(path.unlink, missing_ok=True)
        return
    item = fs.metadata(ref, module)
    if not await referenced(conn, module, item["key"]):
        await asyncio.to_thread(unlink_verified, item)


async def drain(conn):
    async with conn.transaction():
        # Same lock as manual/scheduled backup and migration. Retry if busy.
        if not await conn.fetchval("SELECT pg_try_advisory_xact_lock(875312004)"):
            return 1
        rows = await conn.fetch(
            "SELECT id,module,ref FROM storage_releases WHERE retry_at<=now() ORDER BY id LIMIT $1 FOR UPDATE",
            BATCH,
        )
        for row in rows:
            try:
                await release_one(conn, row["module"], row["ref"])
            except (OSError, ValueError, TypeError) as exc:
                log.warning("Deferred storage release %s (%s)", row["id"], type(exc).__name__)
                await conn.execute(
                    "UPDATE storage_releases SET retry_at=now()+interval '1 minute' WHERE id=$1", row["id"]
                )
                continue
            await conn.execute("DELETE FROM storage_releases WHERE id=$1", row["id"])
        return 0 if len(rows) == BATCH else 60


async def listen():
    url = make_url(get_settings().DATABASE_URL).set(drivername="postgresql")
    while True:
        try:
            conn = await asyncpg.connect(url.render_as_string(hide_password=False), timeout=10)
            try:
                wake = asyncio.Event()
                await conn.add_listener(CHANNEL, lambda *_: wake.set())
                conn.add_termination_listener(lambda *_: wake.set())
                while not conn.is_closed():
                    wake.clear()
                    timeout = await drain(conn)
                    if timeout:
                        with contextlib.suppress(TimeoutError):
                            await asyncio.wait_for(wake.wait(), timeout)
            finally:
                await conn.close(timeout=5)
        except Exception as exc:
            log.warning("Storage release worker reconnecting (%s)", type(exc).__name__)
            await asyncio.sleep(5)


@contextlib.asynccontextmanager
async def worker():
    task = asyncio.create_task(listen(), name="storage-release")
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
