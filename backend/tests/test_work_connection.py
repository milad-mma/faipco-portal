from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, text

from app.api.v1.endpoints import attendance
from app.models.presence_session import PresenceSession
from app.schemas.mobile import NetworkIntervalIn
from app.services.work_connection import day_key, merge, stamp, store, windows

DAY = 14050918


def raw(*times):
    return [{"AttendanceDate": DAY, "AttendanceTime": t} for t in times]


def test_shift_break_and_close():
    cal = {"shift_times": {DAY: (800, 1600)}}
    now = stamp(DAY, 1700)
    assert windows([], cal, False, now) == []
    assert windows(raw(900), {}, False, now) == []
    parts = windows(raw(750, 1100, 1100, 1200), cal, False, now)
    assert [(a, b) for a, b, *_ in parts] == [
        (stamp(DAY, 800), stamp(DAY, 1100)), (stamp(DAY, 1200), stamp(DAY, 1600))]


def test_night_shift_and_late_raw_exit():
    cal = {"shift_times": {DAY: (2200, 3000)}, "shift_days": {DAY: {"cards": [2210, 2510, 2530]}}}
    rows = [{"AttendanceDate": DAY+1, "AttendanceTime": 525}]
    parts = windows(rows, cal, False, stamp(DAY+1, 800))
    assert len(parts) == 2
    assert parts[0][1] == stamp(DAY+1, 110)
    assert parts[1][1] == stamp(DAY+1, 525)
    assert parts[0][2] == parts[1][2]


def test_paired_and_missing_exit():
    r = {"EnterDate": DAY, "EnterTime": 905}
    assert not windows([r], {}, True, stamp(DAY, 1200))
    cal = {"shift_times": {DAY: (800, 1600)}}
    assert windows([r], cal, True, stamp(DAY, 1200))[0][1] == stamp(DAY, 1200)


def test_gaps_are_not_filled():
    t = stamp(DAY, 1000)
    assert len(merge([(t, t), (t, t+timedelta(minutes=1)),
                      (t+timedelta(seconds=61), t+timedelta(minutes=2))])) == 2


@pytest.mark.asyncio
async def test_replay_overlap_and_report_access(monkeypatch):
    pytest.importorskip("aiosqlite")
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as c:
        await c.execute(text("create table employees(id integer primary key, first_name text, last_name text, personnel_code text, site_id int)"))
        await c.execute(text("insert into employees values(1, 'A', 'B', '11', 5)"))
        await c.run_sync(PresenceSession.__table__.create)
    t = stamp(DAY, 1000)
    now = stamp(DAY, 1200)
    allowed = windows(raw(1000, 1100), {"shift_times": {DAY: (800, 1600)}}, False, now)
    ms = int(t.timestamp()*1000)
    batch = [NetworkIntervalIn(start_ms=ms+a, end_ms=ms+b)
             for a,b in [(-20000, 20000), (10000, 50000), (50000, 50001), (60000, 90000)]]
    async with AsyncSession(engine, expire_on_commit=False) as db:
        await store(db, 1, batch, allowed, now)
        assert await store(db, 1, batch, allowed, now) == 0
        assert sorted(await db.scalars(select(PresenceSession.duration_seconds))) == [30, 50]
        monkeypatch.setattr(attendance, "get_sites_with_permission", AsyncMock(return_value={5}))
        params = dict(db=db, current_user=None, shift_date=allowed[0][2], page=1, page_size=10)
        result = await attendance.work_connection_report(**params)
        assert result["total"] == 1 and result["items"][0]["duration_seconds"] == 80
        assert (await attendance.work_connection_report(**params, site_id=8))["total"] == 0
    await engine.dispose()


@pytest.mark.asyncio
async def test_live_reconnect_and_corrected_clock_out(monkeypatch):
    pytest.importorskip("aiosqlite")
    from datetime import datetime, timezone
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from app.services.work_connection import TZ
    now = datetime.now(timezone.utc).replace(microsecond=0)
    day = now.astimezone(TZ).date()
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as c:
        await c.execute(text("create table employees(id integer primary key, first_name text, last_name text, personnel_code text, site_id int)"))
        await c.execute(text("insert into employees values(1, 'A', 'B', '11', 5)"))
        await c.run_sync(PresenceSession.__table__.create)
    monkeypatch.setattr(attendance, "get_sites_with_permission", AsyncMock(return_value={5}))
    start = now - timedelta(minutes=5)
    stop = now + timedelta(hours=2)
    allowed = [(start, now, day, stop)]
    ms = int(now.timestamp()*1000)
    def part(a,b,ended=False):
        return NetworkIntervalIn(start_ms=ms-a*1000, end_ms=ms-b*1000, ended=ended)
    async with AsyncSession(engine, expire_on_commit=False) as db:
        params = dict(db=db, current_user=None, page=1, page_size=10)
        await store(db, 1, [part(100,70,True),part(40,25),part(25,10)], allowed, now)
        r = await attendance.work_connection_report(**params, only_online=True)
        assert r["total"] == 1
        row = r["items"][0]
        assert row["is_online_now"] and row["duration_seconds"] == 60
        assert len(row["intervals"]) == 2 and row["intervals"][1]["ended"]
        await store(db, 1, [part(10,5,True)], allowed, now)
        assert (await attendance.work_connection_report(**params, only_online=True))["total"] == 0
        await store(db, 1, [], [(start, now-timedelta(seconds=20),day,stop)], now)
        corrected = (await attendance.work_connection_report(**params))["items"][0]
        assert corrected["duration_seconds"] == 50
        assert corrected["intervals"][0]["ended"]
    await engine.dispose()
