from datetime import datetime, timedelta, timezone
import os

import pytest
from app.services import live_resources as live


@pytest.fixture(autouse=True)
def reset():
    live.samples.clear()
    yield
    live.samples.clear()


def add(seconds, cpu, ram=40, age=0):
    now = datetime.now(timezone.utc) - timedelta(seconds=age)
    live.append_reading(dict(t=0, busy=0, total=100),
        dict(t=seconds, busy=cpu, total=200, at=now, ram_percent=ram, ram_total_mb=1000,
             ram_used_mb=ram*10, disk_percent=34, disk_total_gb=40, disk_used_gb=13, disk_free_gb=26))


def test_short_peak_and_weighted_average():
    assert live.latest() is None
    add(5, 90, 60)
    add(10, 30)
    assert live.window(15)["cpu"] == 50
    assert live.window(12)["cpu"] == 40
    assert live.window(5)["peak"] == 30
    assert live.latest()["cpu_percent"] == 30
    assert live.window(300)["seconds"] == 15
    assert live.historical(600)["cpu_percent"] == 50
    assert "disk_free_gb" not in live.historical(600)


def test_rollover_staleness_and_gaps():
    add(5, 100)
    for _ in range(60):
        add(5, 1)
    assert live.window(300)["peak"] == 1
    assert live.window(300)["seconds"] == 300
    add(16, 95)
    assert not live.samples
    add(5, 95, age=20)
    assert live.latest() is None
    assert live.historical(600) is None


@pytest.mark.asyncio
async def test_live_api_and_locks():
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.engine import make_url
    from app.api.v1.endpoints.system import router
    from app.db.session import get_db
    from app.core.scheduler import _BACKUP_LOCK_KEY, _SYNC_LOCK_KEY

    url = os.getenv("RETENTION_TEST_URL")
    if not url:
        pytest.skip("Needs local disposable PostgreSQL")
    assert make_url(url).host in ("127.0.0.1", "localhost")
    assert make_url(url).database == "faipco_retention_test"
    engine = create_async_engine(url)
    app = FastAPI()
    app.include_router(router)
    route = next(r for r in router.routes if r.path.endswith("/server-stats/live"))
    guard = next(d.call for d in route.dependant.dependencies if d.name == "_user")
    async def session():
        async with async_sessionmaker(engine)() as db:
            yield db
    app.dependency_overrides[get_db] = session
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get(route.path)).status_code in (401, 403)
            app.dependency_overrides[guard] = lambda: True
            response = await client.get(route.path)
            assert response.json()["sample"] is None
            assert "no-store" in response.headers["cache-control"]
            add(5, 31)
            async with engine.begin() as conn:
                count = await conn.scalar(text("select count(*) from server_stats"))
                for key in (_BACKUP_LOCK_KEY, _SYNC_LOCK_KEY):
                    await conn.execute(text("select pg_advisory_xact_lock(:k)"), {"k": key})
                result = (await client.get(route.path)).json()
                assert result["backup_or_files"] and result["auto_sync"]
                assert result["sample"]["cpu_percent"] == 31
                assert await conn.scalar(text("select count(*) from server_stats")) == count
            assert not (await client.get(route.path)).json()["auto_sync"]
    finally:
        await engine.dispose()
