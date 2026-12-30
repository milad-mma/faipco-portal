"""Small, process-safe deployment event bus for the portal's PWA.

Only deployment version IDs are broadcast. Targeted inbox signals contain no HR data.  Each uvicorn
worker keeps ONE PostgreSQL LISTEN connection, not one database connection per
browser.  A reconnecting browser immediately receives the latest published
version from the live dist/version.json (recovering missed notifications).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import stat
import time
from pathlib import Path

import asyncpg
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.services.cache_service import deployed_cache_refresh

log = logging.getLogger("faipco.releases")
CHANNEL = "faipco_frontend_published"
ANDROID_CHANNEL = "faipco_android_inbox"


class InboxWait(asyncio.Event):
    """Distinguish a drain wakeup from a committed inbox notification."""

    draining = False


android_waiters: dict[int, set[InboxWait]] = {}


def _installer_marker():
    invocation = os.environ.get("INVOCATION_ID", "")
    if re.fullmatch(r"[a-f0-9]{32}", invocation) and int(invocation, 16):
        return Path("/run") / f"faipco-drain-{invocation}"
    return None


def _draining(marker):
    try:
        info = marker.lstat()
        return (stat.S_ISDIR(info.st_mode) and info.st_uid == 0
                and not info.st_mode & 0o022 and 0 <= time.time() - info.st_mtime < 90)
    except OSError:
        return False



def installer_draining():
    marker = _installer_marker()
    return marker is not None and _draining(marker)


CACHE_CHANNEL = "faipco_frontend_cache_refresh"
BUILD_PATTERN = re.compile(r"^[a-zA-Z0-9._-]{1,96}$")
LIVE_VERSION_FILE = Path(__file__).resolve().parents[3] / "frontend" / "dist" / "version.json"


def deployed_build(version_file: Path = LIVE_VERSION_FILE) -> str | None:
    """Never announce a staging build: read only the actively served release."""
    try:
        data = json.loads(version_file.read_text(encoding="utf-8"))
        build = data.get("build")
        if isinstance(build, str) and BUILD_PATTERN.fullmatch(build):
            return build
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return None


def postgres_dsn() -> str:
    return make_url(get_settings().DATABASE_URL).set(drivername="postgresql").render_as_string(hide_password=False)


class ReleaseBus:
    def __init__(self):
        self._owners = {}
        self._subscribers: set[asyncio.Queue[dict[str, str]]] = set()
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._monitor: asyncio.Task | None = None

    def _wake_idle(self):
        # No claims/ACKs or database writes. Do not evict queued events.
        for waiters in android_waiters.values():
            for waiter in waiters:
                waiter.draining = True
                waiter.set()
        for queue in self._subscribers:
            if queue.empty():
                queue.put_nowait({"type": "_installer_restart"})

    async def _watch_installer(self, marker):
        # A single local check per worker, independent of LISTEN connectivity.
        # ASGI shutdown hooks run too late (after Uvicorn drains requests).
        while not self._stop.is_set():
            if (android_waiters or self._subscribers) and _draining(marker):
                self._wake_idle()
            await asyncio.sleep(0.5)

    def subscribe(self, user_id=None) -> asyncio.Queue[dict[str, str]]:
        queue: asyncio.Queue[dict[str, str]] = asyncio.Queue(maxsize=4)
        self._subscribers.add(queue)
        self._owners[queue] = user_id
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, str]]) -> None:
        self._subscribers.discard(queue)
        self._owners.pop(queue, None)

    def _enqueue(self, event: dict[str, str]) -> None:
        for queue in tuple(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(event)

    def broadcast(self, build: str) -> None:
        # Ensure no event from an uncommitted/aborted staging build escapes.
        if isinstance(build, str) and BUILD_PATTERN.fullmatch(build) and deployed_build() == build:
            self._enqueue({"type": "portal.release", "build": build})

    def broadcast_cache_refresh(self, stamp: str) -> None:
        # Ignore stale/delayed notifications after another build has replaced the SW.
        if isinstance(stamp, str) and stamp == deployed_cache_refresh():
            self._enqueue({"type": "portal.cache_refresh", "stamp": stamp})

    def _on_notification(self, _connection, _pid, channel, payload: str) -> None:
        if channel == "faipco_web_pending":
            users = {int(x) for x in payload.split(",") if x.isdecimal() and len(x) <= 12}
            for queue, uid in tuple(self._owners.items()):
                if uid in users and not queue.full():
                    queue.put_nowait({"type": "portal.push_pending"})
        elif channel == ANDROID_CHANNEL and payload.isdecimal():
            for waiter in android_waiters.get(int(payload), ()):
                waiter.set()
        elif channel == CHANNEL:
            self.broadcast(payload)
        elif channel == CACHE_CHANNEL:
            self.broadcast_cache_refresh(payload)

    async def _listen(self) -> None:
        retry = 2
        while not self._stop.is_set():
            connection = None
            terminated = asyncio.Event()
            try:
                connection = await asyncpg.connect(dsn=postgres_dsn(), timeout=10)
                connection.add_termination_listener(lambda _conn: terminated.set())
                await connection.add_listener(CHANNEL, self._on_notification)
                await connection.add_listener(ANDROID_CHANNEL, self._on_notification)
                await connection.add_listener("faipco_web_pending", self._on_notification)
                await connection.add_listener(CACHE_CHANNEL, self._on_notification)
                # Replay the live deployment to clients who connected while
                # this worker's LISTEN connection was temporarily down.
                latest = deployed_build()
                if latest:
                    self.broadcast(latest)
                stamp = deployed_cache_refresh()
                if stamp:
                    self.broadcast_cache_refresh(stamp)
                retry = 2
                stop_wait = asyncio.create_task(self._stop.wait())
                term_wait = asyncio.create_task(terminated.wait())
                try:
                    await asyncio.wait({stop_wait, term_wait}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for pending in (stop_wait, term_wait):
                        pending.cancel()
                    await asyncio.gather(stop_wait, term_wait, return_exceptions=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # Network/database outage must not stop the application.
                log.warning("Release notification listener unavailable: %s", type(exc).__name__)
            finally:
                if connection and not connection.is_closed():
                    try:
                        await connection.close(timeout=2)
                    except Exception:
                        pass
            if not self._stop.is_set():
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=retry)
                except asyncio.TimeoutError:
                    pass
                retry = min(retry * 2, 30)

    def start(self) -> None:
        if self._task is None:
            self._stop.clear()
            marker = _installer_marker()
            if marker is not None:
                self._monitor = asyncio.create_task(self._watch_installer(marker), name="installer-drain")
            self._task = asyncio.create_task(self._listen(), name="release-event-listener")

    async def stop(self) -> None:
        self._stop.set()
        if self._monitor is not None:
            self._monitor.cancel()
            await asyncio.gather(self._monitor, return_exceptions=True)
            self._monitor = None
        if self._task is not None:
            task, self._task = self._task, None
            try:
                await asyncio.wait_for(task, timeout=4)
            except asyncio.TimeoutError:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


async def publish_cache_refresh(stamp: str) -> None:
    """Publish a completed SW rewrite to all workers; raises on notify failure."""
    if deployed_cache_refresh() != stamp:
        raise RuntimeError("A newer frontend deployment replaced the cache refresh")
    connection = await asyncpg.connect(dsn=postgres_dsn(), timeout=10)
    try:
        await connection.execute("SELECT pg_notify($1, $2)", CACHE_CHANNEL, stamp)
    finally:
        await connection.close()


release_bus = ReleaseBus()
