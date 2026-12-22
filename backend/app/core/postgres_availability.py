"""Recognize PostgreSQL outages without treating provider/network errors as DB downtime."""

import logging
import time

OUTAGE_MARKER = "PostgreSQL unavailable to notification workers"
GRACE_SECONDS = 30
REMINDER_SECONDS = 300
logger = logging.getLogger("faipco.database")


def is_pg_outage(exc: BaseException) -> bool:
    # SQLAlchemy wraps asyncpg errors. Only follow explicit causes, never unrelated context.
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if getattr(exc, "sqlstate", None) in {"57P01", "57P03", "08003", "08006"}:
            return True
        if isinstance(exc, (ConnectionError, TimeoutError, FileNotFoundError)):
            tb = exc.__traceback__
            while tb:
                if tb.tb_frame.f_globals.get("__name__") in (
                    "asyncpg.connect_utils",
                    "asyncpg.connection",
                ):
                    return True
                tb = tb.tb_next
        exc = getattr(exc, "orig", None) or exc.__cause__
    return False


def pg_message(message: str) -> bool:
    # Also recognize groups recorded before this release.
    text = message.lower()
    return any(
        s in text
        for s in (
            OUTAGE_MARKER.lower(),
            "cannotconnectnowerror",
            "adminshutdownerror",
            "the database system is shutting down",
            "the database system is starting up",
            "terminating connection due to administrator command",
        )
    )


class OutageMonitor:
    """Observe scheduled attempts. Never run, delay, or resubmit a delivery ourselves."""

    def __init__(self):
        self.started = {}
        self.last_report = None

    async def run(self, lane, operation):
        try:
            result = await operation
        except Exception as exc:
            if not is_pg_outage(exc):
                self.clear(lane)
                raise
            now = time.monotonic()
            if lane not in self.started:
                self.started[lane] = now
                logger.warning(
                    "PostgreSQL unavailable during %s (%s). Next scheduled run retained.",
                    lane,
                    type(exc).__name__,
                )
            if now - self.started[lane] >= GRACE_SECONDS and (
                self.last_report is None or now - self.last_report >= REMINDER_SECONDS
            ):
                self.last_report = now
                # One stable error group across lanes. No credentials, query or message payload.
                logger.error("%s for at least %s seconds", OUTAGE_MARKER, GRACE_SECONDS)
            return None
        self.clear(lane)
        return result

    def clear(self, lane):
        if self.started.pop(lane, None) is not None:
            logger.info("PostgreSQL operation resumed for %s", lane)
        if not self.started:
            self.last_report = None
