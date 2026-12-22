import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import asyncpg
import pytest

from app.core import postgres_availability as pg
from app.services.error_diagnosis import diagnose
from app.services.error_log_service import _category_for


def test_pg_shutdown_beats_push_including_legacy_reports():
    message = "Job _prepare_notices_job raised an exception — CannotConnectNowError: the database system is shutting down"
    assert (
        _category_for("apscheduler.executors.default", message + " push_dispatch.py")
        == "database"
    )
    assert (
        diagnose(dict(kind="error", category="push", message=message))["key"]
        == "database_unavailable"
    )
    assert (
        diagnose(dict(kind="error", category="push", message=pg.OUTAGE_MARKER))["level"]
        == "critical"
    )
    assert (
        diagnose(dict(kind="error", category="push", message="VAPID failed"))["key"]
        == "settings"
    )


@pytest.mark.asyncio
async def test_grace_recovery_and_dedup(monkeypatch, caplog):
    monitor = pg.OutageMonitor()
    fail = AsyncMock(side_effect=asyncpg.CannotConnectNowError("restart"))
    clock = SimpleNamespace(monotonic=lambda: now)
    monkeypatch.setattr(pg, "time", clock)
    with caplog.at_level(logging.ERROR):
        for now in [0, 2, 29, 30, 31, 60]:
            for lane in ["prepare-oa", "prepare-notices"]:
                await monitor.run(lane, fail())
            assert len(caplog.records) == int(now >= 30)
        assert fail.await_count == 12
        for lane in list(monitor.started):
            assert await monitor.run(lane, AsyncMock(return_value=4)()) == 4
        assert not monitor.started
        now = 600
        await monitor.run("prepare-oa", fail())
        assert len(caplog.records) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc",
    [
        asyncio.CancelledError(),
        ValueError(),
        ConnectionRefusedError(),
        asyncpg.InvalidPasswordError(),
        asyncpg.UniqueViolationError(),
    ],
)
async def test_no_swallowing_other_errors(exc):
    with pytest.raises(type(exc)):
        await pg.OutageMonitor().run("push-dispatch", AsyncMock(side_effect=exc)())


@pytest.mark.asyncio
async def test_independent_lanes(monkeypatch):
    from app.core import scheduler
    from app.services import push_dispatch, oa_notification_outbox

    monkeypatch.setattr(scheduler, "_notification_db", pg.OutageMonitor())
    portal = AsyncMock(side_effect=[asyncpg.AdminShutdownError(), 1])
    office = AsyncMock(return_value=1)
    monkeypatch.setattr(push_dispatch, "drain_push_dispatch_jobs", portal)
    monkeypatch.setattr(oa_notification_outbox, "drain_oa_outbox", office)
    await scheduler._prepare_notices_job()
    await scheduler._prepare_notices_job()
    assert office.await_count == portal.await_count == 2
    office.assert_awaited_with(limit=15, prepare_only=True)
    portal.assert_awaited_with(limit=12, prepare_notices=True)
    assert not scheduler._notification_db.started
