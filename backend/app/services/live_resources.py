"""Small per-worker windows of host counters. No storage or client-specific tasks."""
import asyncio
import logging
import time
from collections import deque
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone

import psutil
from sqlalchemy import text

log = logging.getLogger(__name__)
INTERVAL = 5
MAX_AGE = 15
samples = deque(maxlen=180)


def snapshot():
    counters = psutil.cpu_times()._asdict()
    total = sum(v for k, v in counters.items() if k not in ("guest", "guest_nice"))
    busy = total - counters["idle"] - counters.get("iowait", 0)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    return dict(t=time.monotonic(), at=datetime.now(timezone.utc), total=total, busy=busy,
                ram_percent=mem.percent, ram_used_mb=mem.used // 2**20, ram_total_mb=mem.total // 2**20,
                disk_percent=disk.percent, disk_free_gb=disk.free / 2**30, disk_used_gb=disk.used / 2**30, disk_total_gb=disk.total / 2**30)


def append_reading(previous, current):
    elapsed = current["t"] - previous["t"]
    total = current["total"] - previous["total"]
    if not 0 < elapsed <= MAX_AGE or total <= 0:
        samples.clear()
        return
    cpu = 100 * (current["busy"] - previous["busy"]) / total
    samples.append((elapsed, dict(recorded_at=current["at"], cpu_percent=round(max(0, min(cpu, 100)), 1),
                                  **{k: v for k, v in current.items() if k.startswith(("ram_", "disk_"))})))


def window(seconds):
    # Include just the overlapping part of the oldest interval.
    duration = cpu = ram = used = 0.0
    peak = None
    for elapsed, row in reversed(samples):
        weight = min(elapsed, seconds - duration)
        cpu += weight * row["cpu_percent"]
        ram += weight * row["ram_percent"]
        used += weight * row["ram_used_mb"]
        duration += weight
        if peak is None or row["cpu_percent"] > peak["cpu_percent"]:
            peak = row
        if duration >= seconds:
            break
    if not duration:
        return None
    return dict(seconds=int(duration), cpu=round(cpu/duration, 1), ram=round(ram/duration, 1),
                used_mb=round(used / duration), peak=peak["cpu_percent"], peak_at=peak["recorded_at"])


def latest():
    if not samples:
        return None
    row = samples[-1][1]
    age = (datetime.now(timezone.utc) - row["recorded_at"]).total_seconds()
    return row if 0 <= age < MAX_AGE else None


def historical(seconds):
    row = latest()
    if not row:
        return None
    avg = window(seconds)
    row = {k: v for k, v in row.items() if k != "disk_free_gb"}
    return dict(row, cpu_percent=avg["cpu"], ram_percent=avg["ram"],
                ram_used_mb=avg["used_mb"])


async def collect():
    previous = None
    while True:
        try:
            current = await asyncio.to_thread(snapshot)
            if previous is not None:
                append_reading(previous, current)
            previous = current
        except Exception:
            previous = None
            samples.clear()
            log.exception("Resource sampling failed")
        await asyncio.sleep(INTERVAL)


@asynccontextmanager
async def monitor():
    samples.clear()
    task = asyncio.create_task(collect())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        samples.clear()


async def live_report(db):
    from app.core.scheduler import _BACKUP_LOCK_KEY, _SYNC_LOCK_KEY

    # These are shared locks for multiple tasks, not proof of a particular cause.
    locks = (await db.execute(text("""
        SELECT objid::bigint FROM pg_locks
        WHERE locktype='advisory' AND granted AND classid=0 AND objsubid=1
          AND database=(SELECT oid FROM pg_database WHERE datname=current_database())
          AND objid::bigint IN (:backup, :sync)
    """), dict(backup=_BACKUP_LOCK_KEY, sync=_SYNC_LOCK_KEY))).scalars().all()
    row = latest()
    trend = []
    if row:
        for _, reading in reversed(samples):
            if (row["recorded_at"] - reading["recorded_at"]).total_seconds() >= 300:
                break
            trend.append((reading["recorded_at"], reading["cpu_percent"], reading["ram_percent"]))
    return dict(sample=row, trend=trend[::-1], recent=window(300) if row else None,
                backup_or_files=_BACKUP_LOCK_KEY in locks, auto_sync=_SYNC_LOCK_KEY in locks)
