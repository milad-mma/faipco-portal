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
    assert windows(raw(1630), cal, False, now) == []
    parts = windows(raw(750, 1100, 1100, 1200), cal, False, now)
    assert [(a, b) for a, b, *_ in parts] == [
        (stamp(DAY, 800), stamp(DAY, 1100)), (stamp(DAY, 1200), now)]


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


def paired_row(a, b=None):
    return dict(EnterDate=DAY, EnterTime=a, ExitDate=DAY if b is not None else None, ExitTime=b)


@pytest.mark.parametrize("paired", [True, False])
def test_overtime_ownership_and_exit(paired):
    cal = {"shift_times": {DAY: (800, 1600)}}
    def spans(*times, schedule=cal, at=2300):
        rows = [paired_row(*times[i:i+2]) for i in range(0, len(times), 2)] if paired else raw(*times)
        return windows(rows, schedule, paired, stamp(DAY, at))
    assert spans(800, at=1700)[0][1] == stamp(DAY, 1700)
    assert spans(800)[0][1] == stamp(DAY, 2200)
    assert spans(800, 2230)[0][1] == stamp(DAY, 2230)
    assert [(a,b) for a,b,*_ in spans(800, 1200, 1300, 1615, 1645, 1730)] == [
        (stamp(DAY, a), stamp(DAY, b)) for a,b in [(800,1200),(1300,1615),(1645,1730)]]
    night = {"shift_times": {DAY:(2200,3000), DAY+1:(800,1600)}}
    assert spans(2200, schedule=night, at=3300)[0][1] == stamp(DAY+1, 800)


@pytest.mark.parametrize("with_cards", [False, True])
def test_night_shift_overtime_and_next_entry(with_cards):
    cal = {"shift_times": {DAY:(2200,3000), DAY+1:(900,1700)},
           "shift_days": {DAY: {"cards":[2200, 3130]}}}
    if not with_cards:
        cal.pop("shift_days")
    rows = raw(2200) + [dict(AttendanceDate=DAY+1,AttendanceTime=t) for t in (730,850)]
    result = windows(rows, cal, False, stamp(DAY+1, 1000))
    assert [(a,b) for a,b,*_ in result] == [
        (stamp(DAY,2200),stamp(DAY+1,730)), (stamp(DAY+1,900),stamp(DAY+1,1000))]


@pytest.mark.asyncio
async def test_device_windows_overtime_report(monkeypatch):
    from datetime import datetime
    from types import SimpleNamespace
    from app.api.v1.endpoints import mobile
    from app.services import work_connection as wc
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    pytest.importorskip("aiosqlite")
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as c:
        await c.execute(text("create table employees(id integer primary key, first_name text, last_name text, personnel_code text, site_id int)"))
        await c.execute(text("insert into employees values(1, 'A', 'B', '11', 5)"))
        await c.run_sync(PresenceSession.__table__.create)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)
    now = stamp(DAY,1700)
    punches = raw(800)
    async def authorized(db, employee_id, instant):
        return windows(punches, {"shift_times": {DAY:(800,1600)}}, False, instant)
    monkeypatch.setattr(wc, "authorized_windows", authorized)
    monkeypatch.setattr(mobile, "_work_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(attendance, "get_sites_with_permission", AsyncMock(return_value={5}))
    for module in (attendance, mobile):
        monkeypatch.setattr(module, "datetime", Clock)
    device = SimpleNamespace(employee_id=1)
    def ms(t):
        return int(t.timestamp()*1000)
    def sample(t, ended=False):
        return NetworkIntervalIn(start_ms=ms(t)-15000, end_ms=ms(t), ended=ended)
    async with AsyncSession(engine, expire_on_commit=False) as db:
        params = dict(db=db, current_user=None, page=1, page_size=10)
        async def report(**kw):
            return await attendance.work_connection_report(**params, **kw)
        async def send(*events):
            return await mobile.device_connectivity(SimpleNamespace(intervals=events), device, db)
        for endpoint in (mobile.work_windows, mobile.sync_work_windows):
            assert (await endpoint(device, db))["windows"] == [[ms(stamp(DAY,800)),ms(now)]]
        events = [sample(stamp(DAY,1550),True), sample(now)]
        assert (await send(*events))["applied"] == 2
        assert (await send(*events))["applied"] == 0
        row = (await report(only_online=True))["items"][0]
        assert row["duration_seconds"] == 30 and row["is_online_now"]
        assert row["intervals"][0]["shift_end"].replace(tzinfo=wc.UTC) == stamp(DAY,1600)
        now += timedelta(seconds=45)
        assert (await report())["total"] == 0
        await send(sample(now,True))
        assert (await report(only_online=True))["total"] == 0
        now = stamp(DAY,1730)
        await send(sample(now))
        assert (await report())["total"] == 1
        punches = raw(800,1730)
        await mobile.sync_work_windows(device,db)
        assert (await report())["total"] == 0
        history = dict(shift_date=now.astimezone(wc.TZ).date())
        item = (await report(**history))["items"][0]
        assert item["duration_seconds"] == 60 and not item["is_online_now"]
        assert item["intervals"][0]["ended"]
        now += timedelta(hours=1)
        punches = raw(800,1715)
        await mobile.sync_work_windows(device,db)
        assert (await report(**history))["items"][0]["duration_seconds"] == 45
    await engine.dispose()


@pytest.mark.asyncio
async def test_continuous_overtime_until_exact_exit():
    pytest.importorskip("aiosqlite")
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from app.services.work_connection import has_open_window
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as c:
        await c.execute(text("create table employees(id integer primary key)"))
        await c.execute(text("insert into employees values(1)"))
        await c.run_sync(PresenceSession.__table__.create)
    start, exit_at = stamp(DAY,800), stamp(DAY,1730)
    cal = {"shift_times":{DAY:(800,1600)}}
    start_ms = int(start.timestamp()*1000)
    events = [NetworkIntervalIn(start_ms=t, end_ms=t+15000)
              for t in range(start_ms, int(exit_at.timestamp()*1000), 15000)]
    async with AsyncSession(engine, expire_on_commit=False) as db:
        for i in range(0, len(events), 200):
            batch = events[i:i+200]
            now = start + timedelta(seconds=15*(i+len(batch)))
            allowed = windows(raw(800), cal, False, now)
            assert has_open_window(allowed, now)
            await store(db, 1, batch, allowed, now)
        allowed = windows(raw(800,1730), cal, False, exit_at)
        assert not has_open_window(allowed, exit_at)
        await store(db, 1, [], allowed, exit_at)
        row = (await db.scalars(select(PresenceSession))).one()
        assert row.duration_seconds == 34200
        assert row.last_seen_at is None
        assert row.work_shift_end.replace(tzinfo=start.tzinfo) == stamp(DAY,1600)
    await engine.dispose()
