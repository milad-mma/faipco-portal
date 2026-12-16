"""Bounded host-local telemetry. No request values, credentials or raw SQL."""
import hashlib
import json
import logging
import os
import re
import stat
import tempfile
import time
from collections import deque
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from functools import wraps
from pathlib import Path

import psutil
from sqlalchemy import event

log = logging.getLogger(__name__)
# Buckets are upper bounds in milliseconds. One bounded histogram per five seconds.
LIMITS = (10, 25, 50, 75, 100, 150, 200, 300, 400, 500, 750, 1000, 1500, 2000, 3000, 5000, 10000, 30000)
buckets = deque(maxlen=13)
queries = deque(maxlen=60)
started = time.time()
backup = None
current_run = ContextVar("backup_run", default=None)
current_file = ContextVar("backup_part", default=None)
root = Path("/dev/shm") / ("faipco-%d-%s" % (
    os.getuid() if hasattr(os, "getuid") else 0,
    hashlib.sha256(str(Path(__file__).resolve().parents[2]).encode()).hexdigest()[:16]))
proc_previous = {}


def request(seconds, status):
    stamp = int(time.time() // 5)
    if not buckets or buckets[-1]["stamp"] != stamp:
        buckets.append(dict(stamp=stamp, count=0, failed=0, ms=0, maximum=0, bins=[0]*(len(LIMITS)+1)))
    row = buckets[-1]
    ms = max(0, seconds * 1000)
    row["count"] += 1
    row["failed"] += int(status >= 500)
    row["ms"] += ms
    row["maximum"] = max(ms, row["maximum"])
    for i, limit in enumerate(LIMITS):
        if ms <= limit:
            row["bins"][i] += 1
            return
    row["bins"][-1] += 1


def before_sql(conn, cursor, statement, params, context, many):
    if context is not None:
        context.faipco_timer = time.perf_counter()


def after_sql(conn, cursor, statement, params, context, many):
    start = getattr(context, "faipco_timer", None)
    if start is None:
        return
    elapsed = (time.perf_counter() - start) * 1000
    if elapsed < 100:
        return
    # Only output a whitelisted model table and operation. Never interpolate parameters.
    try:
        from app.db.session import Base
        op = statement.lstrip()[:12].split()[0].upper()
        if op not in ("SELECT", "INSERT", "UPDATE", "DELETE", "WITH"):
            return
        table = next((name for name in re.findall(
            r'\b(?:FROM|JOIN|INTO|UPDATE)\s+"?([a-zA-Z_][\w]*)', statement[:3000], re.I
        ) if name in Base.metadata.tables), None)
        queries.append(dict(at=time.time(), ms=round(elapsed, 1), op=op, table=table,
                            key=hashlib.sha256(statement.encode()).hexdigest()[:10]))
    except Exception:
        # Instrumentation must not change a successful statement's outcome.
        return


def sql_hooks(enable):
    from app.db.session import engine
    for name, callback in (("before_cursor_execute", before_sql), ("after_cursor_execute", after_sql)):
        if event.contains(engine.sync_engine, name, callback) != enable:
            (event.listen if enable else event.remove)(engine.sync_engine, name, callback)


def observe_backup(fn):
    @wraps(fn)
    async def wrapper(*args, **kwargs):
        global backup
        run = dict(at=time.time(), trigger=kwargs.get("trigger", args[1] if len(args) > 1 else "scheduled"),
                   state="running", parts=[], build=None)
        previous = backup
        backup = run
        token = current_run.set(run)
        try:
            result = await fn(*args, **kwargs)
            run["state"] = "ok" if result.get("ok") else "failed"
            if result.get("ok") and result.get("filename") is None and backup is run:
                backup = previous
            return result
        finally:
            current_run.reset(token)
            run["duration"] = round(time.time() - run["at"], 3)
            if run["state"] == "running":
                run["state"] = "failed"
    return wrapper


@contextmanager
def delivery(kind, part):
    row = dict(kind=kind, part=part, size=None, state="running", at=time.time())
    run = current_run.get()
    if run is not None:
        run["parts"].append(row)
    token = current_file.set(row)
    try:
        yield
        row["state"] = "ok"
    finally:
        if row["state"] == "running":
            row["state"] = "failed"
        row["duration"] = round(time.time() - row["at"], 3)
        current_file.reset(token)


def record_size(size):
    row = current_file.get()
    if row is not None:
        row["size"] = size


@contextmanager
def timed_step(name):
    row = current_file.get()
    if row is None:
        yield
        return
    start = time.monotonic()
    row["phase"] = name
    try:
        yield
    finally:
        row[name] = round(time.monotonic() - start, 3)
        row.pop("phase", None)


@contextmanager
def building():
    start = time.monotonic()
    try:
        yield
    finally:
        run = current_run.get()
        if run is not None:
            run["build"] = round(time.monotonic() - start, 3)


def host():
    """Only public OS counters. Do not fetch command lines, open files or users."""
    global proc_previous
    now = time.monotonic()
    cores = psutil.cpu_count() or 1
    current, processes = {}, []
    for proc in psutil.process_iter():
        try:
            with proc.oneshot():
                key = (proc.pid, proc.create_time())
                usage = proc.cpu_times()
                cpu = usage.user + usage.system
                current[key] = (cpu, now)
                prev, last = proc_previous.get(key, (cpu, now))
                pct = max(0, (cpu - prev) * 100 / (now - last) / cores) if now > last else 0
                rss = proc.memory_info().rss
                name = proc.name()[:40]
                if rss or pct:
                    processes.append(dict(name=name, pid=proc.pid, cpu=round(pct, 2), mb=round(rss/2**20, 1)))
        except (psutil.Error, OSError, ValueError):
            continue
    proc_previous = current
    net = psutil.net_io_counters(pernic=True)
    swap = psutil.swap_memory()
    return dict(cores=cores, uptime=max(0, int(time.time()-psutil.boot_time())),
                swap_percent=swap.percent, swap_used=swap.used/2**30, swap_total=swap.total/2**30,
                sent=sum(v.bytes_sent for k,v in net.items() if k != "lo"),
                received=sum(v.bytes_recv for k,v in net.items() if k != "lo"),
                processes=sorted(processes, key=lambda x: (-x["cpu"], -x["mb"]))[:8])


def publish(data):
    # Atomic replacement on Linux tmpfs. A private directory scoped to this installation.
    root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("Invalid resource directory")
    path = root / f"{os.getpid()}.json"
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as out:
        try:
            out.write(json.dumps(data).encode())
            out.flush()
            os.replace(out.name, path)
        finally:
            with suppress(FileNotFoundError):
                os.unlink(out.name)
    result = [data]
    for peer in root.glob("*.json"):
        if peer == path or peer.is_symlink() or not peer.stem.isdigit():
            continue
        try:
            if time.time() - peer.stat().st_mtime > 60:
                peer.unlink(missing_ok=True)
                continue
            other = json.loads(peer.read_bytes())
            if abs(data["at"] - other["at"]) < 15:
                result.append(other)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return result


def summarize(workers, now):
    # Combine the last twelve completed five-second buckets, excluding the current partial bucket.
    end = int(now // 5)
    rows = [b for w in workers for b in w["buckets"] if end-12 <= b["stamp"] < end]
    duration = max(1, min(60, end*5 - min(w["started"] for w in workers)))
    count = sum(b["count"] for b in rows)
    p95, n = None, 0
    if count:
        for i, limit in enumerate((*LIMITS, max(b["maximum"] for b in rows))):
            n += sum(b["bins"][i] for b in rows)
            if n * 100 >= 95 * count:
                p95 = round(limit)
                break
    queries_by_key = {}
    for w in workers:
        for q in w["queries"]:
            if now - q["at"] <= 300:
                old = queries_by_key.get(q["key"])
                if not old or old["ms"] < q["ms"]:
                    queries_by_key[q["key"]] = q
    return dict(workers=len(workers), count=count, seconds=round(duration), rps=round(count/duration, 2),
                failed=sum(b["failed"] for b in rows), p95=p95,
                avg=round(sum(b["ms"] for b in rows)/count, 1) if count else None,
                slow=sorted(queries_by_key.values(), key=lambda q: -q["ms"])[:5],
                backup=max((w["backup"] for w in workers if w["backup"]), key=lambda b: b["at"], default=None))
