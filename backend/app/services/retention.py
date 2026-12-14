"""Daily retention. Only the fixed policies below can select or delete rows."""
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from app.db.session import AsyncSessionLocal
from app.models.system_setting import SystemSetting

TEHRAN = ZoneInfo("Asia/Tehran")
log = logging.getLogger(__name__)


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    days: int = Field(ge=1, le=3650)
    clock: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


@dataclass(frozen=True)
class Rule:
    default: Schedule
    table: str
    oldest: str
    scope: str
    eligible: str


# Reserve the most recent successful run per site even if it carries warnings.
SYNC_SAFE = """r.finished_at < :cutoff AND (r.status <> 'success' OR EXISTS (
 SELECT 1 FROM sync_logs newer WHERE newer.site_id=r.site_id AND newer.status='success'
 AND (newer.finished_at,newer.id) > (r.finished_at,r.id)))"""
CLEAN = "r.status='success' AND coalesce(trim(r.warning_message),'')='' AND coalesce(trim(r.error_message),'')=''"
RULES = {
    "portal": Rule(Schedule(days=15, clock="02:10"), "presence_sessions", "connected_at",
                   "r.kind='app'", "r.disconnected_at < :cutoff"),
    "work": Rule(Schedule(days=30, clock="02:20"), "presence_sessions", "connected_at",
                 "r.kind='work_net'", "r.disconnected_at < :cutoff AND r.work_shift_end < :cutoff"),
    "android": Rule(Schedule(days=30, clock="02:30"), "android_notification_inbox", "created_at",
                    "true", "r.expires_at < :cutoff AND (r.lease_until IS NULL OR r.lease_until < :now)"),
    "errors": Rule(Schedule(days=30, clock="03:20"), "error_log_occurrences", "occurred_at",
                   "true", "r.occurred_at < :cutoff"),
    "sync": Rule(Schedule(days=30, clock="03:30"), "sync_logs", "started_at", CLEAN, SYNC_SAFE),
    "issues": Rule(Schedule(days=90, clock="03:40"), "sync_logs", "started_at",
                   f"r.status IN ('failed','partial','success') AND NOT ({CLEAN})", SYNC_SAFE),
}
MODULES = {"presence": ("portal", "work"), "android": ("android",),
           "errors": ("errors",), "sync": ("sync", "issues")}


async def settings(db):
    return dict((await db.execute(select(SystemSetting.key, SystemSetting.value)
                                 .where(SystemSetting.key.like("retention.%")))).all())


def schedule(values, key):
    name = f"retention.config.{key}"
    return Schedule.model_validate_json(values[name]) if name in values else RULES[key].default


async def store(db, name, value):
    stmt = insert(SystemSetting).values(key="retention." + name, value=value)
    await db.execute(stmt.on_conflict_do_update(index_elements=["key"], set_={"value": value}))


async def lock(db, key):
    # Transaction-scoped: a rollback, worker crash or connection loss releases it.
    await db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": 875313100 + list(RULES).index(key)})


async def stats(db, key, days, now):
    rule = RULES[key]
    extra = ", min(expires_at) AS first_expiry, count(*) FILTER (WHERE created_at IS NULL) AS legacy" if key == "android" else ""
    sql = f"""SELECT min(r.{rule.oldest}) AS oldest, count(*) AS total,
        count(*) FILTER (WHERE {rule.eligible}) AS eligible {extra}
        FROM {rule.table} r WHERE {rule.scope}"""
    return dict((await db.execute(text(sql), {"cutoff": now - timedelta(days=days), "now": now})).mappings().one())


async def remove(db, table, where, binds):
    # Bounded statements, one atomic transaction including the execution receipt.
    removed = 0
    while True:
        result = await db.execute(text(f"""WITH targets AS (
            SELECT r.id FROM {table} r WHERE {where} ORDER BY r.id LIMIT 2000 FOR UPDATE
        ) DELETE FROM {table} d USING targets t WHERE d.id=t.id"""), binds)
        removed += result.rowcount
        if result.rowcount < 2000:
            return removed


async def run_due(db, key, now):
    import json
    await lock(db, key)
    values = await settings(db)
    cfg = schedule(values, key)
    local = now.astimezone(TEHRAN)
    slot = local.strftime("%Y-%m-%d ") + cfg.clock
    last = json.loads(values.get(f"retention.last.{key}", "{}"))
    if local.strftime("%H:%M") != cfg.clock or last.get("slot") == slot:
        return
    rule = RULES[key]
    binds = {"now": now, "cutoff": now - timedelta(days=cfg.days)}
    await db.execute(text("SET LOCAL lock_timeout = '3s'"))
    count = await remove(db, rule.table, f"({rule.scope}) AND ({rule.eligible})", binds)
    groups = 0
    if key == "errors":
        groups = await remove(db, "error_logs", """r.last_seen < :cutoff AND NOT EXISTS (
          SELECT 1 FROM error_log_occurrences o WHERE o.error_id=r.id)""", binds)
    receipt = dict(slot=slot, at=now.isoformat(), removed=count, groups=groups, days=cfg.days)
    await store(db, "last." + key, json.dumps(receipt))
    return receipt


async def tick(factory=AsyncSessionLocal, now=None):
    now = now or datetime.now(timezone.utc)
    async with factory() as db:
        values = await settings(db)
    for key in RULES:
        try:
            if schedule(values, key).clock != now.astimezone(TEHRAN).strftime("%H:%M"):
                continue
            async with factory() as db, db.begin():
                done = await run_due(db, key, now)
            if done:
                log.info("retention %s %s", key, done)
        except Exception:
            log.exception("Retention failed for %s", key)
