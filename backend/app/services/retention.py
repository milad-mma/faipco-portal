"""Daily retention. Only the fixed policies below can select or delete rows."""
import json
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
# One deadline per job and all its devices: deleting a parent cascades to deliveries.
# Preserve any device still waiting, recent receipts, and live Android/web leases.
DISPATCH_SAFE = """
 r.status IN ('accepted','partial','not_accepted','no_devices','no_targets','expired','cancelled')
 AND r.finished_at < :cutoff AND r.deadline_at < :now
 AND NOT EXISTS (
    SELECT 1 FROM push_dispatch_deliveries d WHERE d.job_id=r.id AND (
      d.status NOT IN ('accepted','failed','stale','expired','ineligible')
      OR greatest(d.accepted_at,d.received_at,d.opened_at) >= :cutoff))
 AND NOT EXISTS (
    SELECT 1 FROM android_notification_inbox i WHERE i.event_key=r.key
    AND (i.expires_at >= :now OR i.lease_until >= :now))
"""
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
    "dispatch": Rule(Schedule(days=30, clock="02:30"), "push_dispatch_jobs", "created_at",
                     "r.origin = :origin AND r.status <> 'purged'", DISPATCH_SAFE),
}
MODULES = {"tracking": ("dispatch", "android"), "presence": ("portal", "work"), "android": ("android",),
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


def params(key, days, now):
    binds = {"now": now, "cutoff": now - timedelta(days=days)}
    if key == "dispatch":
        from app.services.push_dispatch import dispatch_origin
        binds["origin"] = dispatch_origin()
    return binds


async def stats(db, key, days, now):
    rule = RULES[key]
    if key == "dispatch":
        sql = f"""WITH events AS (
            SELECT r.id, r.created_at, ({rule.eligible}) AS ready
            FROM push_dispatch_jobs r WHERE {rule.scope}
        )
        SELECT min(e.created_at) AS oldest, count(DISTINCT e.id) AS total,
            count(DISTINCT e.id) FILTER (WHERE e.ready) AS eligible,
            count(d.id) AS devices, count(d.id) FILTER (WHERE e.ready) AS eligible_devices
        FROM events e LEFT JOIN push_dispatch_deliveries d ON d.job_id=e.id"""
        return dict((await db.execute(text(sql), params(key, days, now))).mappings().one())
    extra = ", min(expires_at) AS first_expiry, count(*) FILTER (WHERE created_at IS NULL) AS legacy" if key == "android" else ""
    sql = f"""SELECT min(r.{rule.oldest}) AS oldest, count(*) AS total,
        count(*) FILTER (WHERE {rule.eligible}) AS eligible {extra}
        FROM {rule.table} r WHERE {rule.scope}"""
    return dict((await db.execute(text(sql), params(key, days, now))).mappings().one())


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


async def remove_dispatch(db, rule, binds):
    # Lock parent and receipts before rechecking eligibility. A concurrent receipt
    # that arrived while we waited must protect the entire event.
    jobs = devices = 0
    where = f"({rule.scope}) AND ({rule.eligible})"
    while True:
        ids = (await db.execute(text(f"""SELECT r.id FROM push_dispatch_jobs r
            WHERE {where} ORDER BY r.id LIMIT 500 FOR UPDATE"""), binds)).scalars().all()
        if not ids:
            break
        batch = {**binds, "ids": ids}
        await db.execute(text("""SELECT id FROM push_dispatch_deliveries
            WHERE job_id=ANY(CAST(:ids AS integer[])) ORDER BY id FOR UPDATE"""), {"ids": ids})
        # INSERT ... ON CONFLICT(key) is the existing duplicate-send guard.
        # Preserve its unique key and strip identifying/report fields atomically.
        purged = (await db.execute(text(f"""UPDATE push_dispatch_jobs r SET
            status='purged', user_ids=NULL, body=NULL, notice_id=NULL, url='',
            target_count=0, no_device_count=0, last_error=NULL, priority='', notice_type='',
            initialized=true, finished_at=NULL, created_at=:now, next_attempt_at=:now, deadline_at=:now
            WHERE r.id=ANY(CAST(:ids AS integer[])) AND {where} RETURNING r.id"""), batch)).scalars().all()
        if not purged:
            break
        deleted = await db.execute(text("""DELETE FROM push_dispatch_deliveries
            WHERE job_id=ANY(CAST(:ids AS integer[]))"""), {"ids": purged})
        jobs += len(purged)
        devices += deleted.rowcount
        if len(ids) < 500:
            break
    return jobs, devices


def due_slot(values, key, now):
    """Coalesce missed Tehran slots. Never backdate a changed policy."""
    if key == "dispatch" and "retention.config.dispatch" not in values:
        return None
    local = now.astimezone(TEHRAN)
    hour, minute = map(int, schedule(values, key).clock.split(":"))
    slot = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    last = json.loads(values.get(f"retention.last.{key}", "{}")).get("slot")
    since = values.get(f"retention.since.{key}")
    if slot > local:
        if not (last or since):
            return None
        slot -= timedelta(days=1)
    stamp = slot.strftime("%Y-%m-%d %H:%M")
    if (last and stamp <= last) or (since and stamp < since):
        return None
    return slot


async def run_due(db, key, now):
    await lock(db, key)
    values = await settings(db)
    due = due_slot(values, key, now)
    if due is None:
        # Remember the first observation before today's first scheduled run,
        # even if the next tick will arrive across midnight.
        if (key != "dispatch" or "retention.config.dispatch" in values) and not (
            f"retention.since.{key}" in values or f"retention.last.{key}" in values
        ):
            await store(db, "since." + key, now.astimezone(TEHRAN).strftime("%Y-%m-%d %H:%M"))
        return
    cfg = schedule(values, key)
    slot = due.strftime("%Y-%m-%d %H:%M")
    delayed = now >= due + timedelta(minutes=1)
    rule = RULES[key]
    binds = params(key, cfg.days, now)
    if delayed:
        binds["cutoff"] = due.astimezone(timezone.utc) - timedelta(days=cfg.days)
    await db.execute(text("SET LOCAL lock_timeout = '3s'"))
    devices = 0
    if key == "dispatch":
        count, devices = await remove_dispatch(db, rule, binds)
    else:
        count = await remove(db, rule.table, f"({rule.scope}) AND ({rule.eligible})", binds)
    groups = 0
    if key == "errors":
        groups = await remove(db, "error_logs", """r.last_seen < :cutoff AND NOT EXISTS (
          SELECT 1 FROM error_log_occurrences o WHERE o.error_id=r.id)""", binds)
    receipt = dict(slot=slot, catch_up=delayed, at=now.isoformat(), removed=count, devices=devices, groups=groups, days=cfg.days)
    await store(db, "last." + key, json.dumps(receipt))
    return receipt


async def tick(factory=AsyncSessionLocal, now=None):
    now = now or datetime.now(timezone.utc)
    async with factory() as db:
        values = await settings(db)
    for key in RULES:
        try:
            if key == "dispatch" and "retention.config.dispatch" not in values:
                continue
            if (f"retention.since.{key}" in values or f"retention.last.{key}" in values) and due_slot(values, key, now) is None:
                continue
            async with factory() as db, db.begin():
                done = await run_due(db, key, now)
            if done:
                log.info("retention %s %s", key, done)
        except Exception:
            log.exception("Retention failed for %s", key)
