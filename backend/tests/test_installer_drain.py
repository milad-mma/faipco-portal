"""Installer restart tests. PG case requires an empty, migrated, disposable database."""

import asyncio
import os
import stat
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.api.v1.endpoints import mobile
from app.services import android_delivery as native, release_events as events


def request():
    return SimpleNamespace(state=SimpleNamespace())


def test_marker_identity(monkeypatch):
    for bad in ("", "0" * 32, "../run", "a" * 31):
        monkeypatch.setenv("INVOCATION_ID", bad)
        assert events._installer_marker() is None
    monkeypatch.setenv("INVOCATION_ID", "b" * 32)
    assert events._installer_marker().name == "faipco-drain-" + "b" * 32
    for uid, mode, age, expected in [
        (0, stat.S_IFDIR | 0o755, 0, True),
        (33, stat.S_IFDIR | 0o755, 0, False),
        (0, stat.S_IFDIR | 0o777, 0, False),
        (0, stat.S_IFLNK, 0, False),
        (0, stat.S_IFDIR | 0o755, 92, False),
    ]:
        info = SimpleNamespace(st_mode=mode, st_uid=uid, st_mtime=time.time() - age)
        assert events._draining(SimpleNamespace(lstat=lambda: info)) is expected


@pytest.mark.asyncio
async def test_empty_polls_only(monkeypatch):
    bus = events.ReleaseBus()
    queues = [bus.subscribe(i) for i in range(3)]
    bus._on_notification(None, 0, "faipco_web_pending", "1,2")
    monkeypatch.setattr(mobile.svc, "active_device_session", AsyncMock(return_value=4))
    calls = AsyncMock(return_value=[])
    monkeypatch.setattr(native, "take", calls)
    polls = [
        asyncio.create_task(mobile.native_inbox(request(), True, "test", SimpleNamespace(id=i), None))
        for i in range(300)
    ]
    await asyncio.sleep(0.02)
    assert len(events.android_waiters) == 300
    bus._wake_idle()
    results = await asyncio.wait_for(asyncio.gather(*polls), 2)
    assert all(r.status_code == 503 and r.headers["Retry-After"] == "2" for r in results)
    assert calls.await_count == 300 and not events.android_waiters
    assert [q.get_nowait()["type"] for q in queues] == [
        "_installer_restart",
        "portal.push_pending",
        "portal.push_pending",
    ]

    async def deliver(*args):
        bus._wake_idle()
        return [{"id": 123}]

    monkeypatch.setattr(native, "take", deliver)
    assert await mobile.native_inbox(request(), True, "test", SimpleNamespace(id=1), None) == {
        "items": [{"id": 123}]
    }
    assert not events.android_waiters


@pytest.mark.asyncio
async def test_normal_wakeup_and_revalidation(monkeypatch):
    monkeypatch.setattr(mobile.svc, "active_device_session", AsyncMock(return_value=7))
    dev = SimpleNamespace(id=6)
    monkeypatch.setattr(mobile, "current_device", AsyncMock(return_value=dev))
    monkeypatch.setattr(mobile, "require_feature", AsyncMock())
    monkeypatch.setattr(native, "take", AsyncMock(side_effect=[[], [{"id": 3}]]))
    poll = asyncio.create_task(mobile.native_inbox(request(), True, "test", dev, None))
    await asyncio.sleep(0.01)
    events.release_bus._on_notification(None, 0, events.ANDROID_CHANNEL, "7")
    await asyncio.sleep(0.01)
    assert not poll.done()
    events.release_bus._on_notification(None, 0, events.ANDROID_CHANNEL, "6")
    assert await asyncio.wait_for(poll, 1) == {"items": [{"id": 3}]}
    mobile.current_device.assert_awaited_once()
    assert not events.android_waiters


@pytest.mark.skipif(not os.getenv("DRAIN_TEST_URL"), reason="Requires dedicated local migrated PostgreSQL")
@pytest.mark.asyncio
async def test_durable_race_restart_receipt():
    from sqlalchemy import select
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.models.employee import Employee
    from app.models.mobile_device import MobileDevice
    from app.models.site import Site
    from app.models.user import User
    from app.models.user_session import UserSession
    from app.models.system_setting import SystemSetting
    from app.models.push_dispatch import PushDispatchJob, PushDispatchDelivery
    from app.services.push_dispatch import add_devices

    url = make_url(os.environ["DRAIN_TEST_URL"])
    assert url.host == "127.0.0.1" and url.database == "faipco_drain_test" and not url.query
    engine = create_async_engine(url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    try:
        async with sessions() as db:
            assert not await db.scalar(select(User.id).limit(1))
            db.add(Site(id=71, name="test", code="71"))
            await db.flush()
            db.add(
                Employee(
                    id=71,
                    site_id=71,
                    first_name="test",
                    last_name="test",
                    personnel_code="71",
                    is_enabled=True,
                )
            )
            await db.flush()
            db.add(User(id=71, employee_id=71, username="synthetic", password_hash="unused"))
            await db.flush()
            dev = MobileDevice(
                id=71,
                user_id=71,
                employee_id=71,
                device_uid="test",
                session_sid="app",
                token_hash="unused",
                created_at=now,
                perm_notifications=True,
                app_version_code=10011,
            )
            db.add_all(
                [
                    dev,
                    UserSession(
                        id=71, user_id=71, sid="app", client_app="android", created_at=now, last_seen_at=now
                    ),
                    SystemSetting(key="mobile_app_feature_enabled", value="true"),
                ]
            )
            await db.flush()
            assert await native.register_transport(db, dev, 71)
            await db.commit()
            poll = asyncio.create_task(mobile.native_inbox(request(), True, "test", dev, db))
            for _ in range(200):
                if events.android_waiters.get(71) and not db.in_transaction():
                    break
                await asyncio.sleep(0.01)
            assert not poll.done() and events.android_waiters[71]

            async def publish(key):
                async with sessions() as producer:
                    job = PushDispatchJob(
                        key="dispatch:" + key,
                        user_ids=[71],
                        origin="test",
                        url="/notices",
                        body="test",
                        priority="normal",
                        notice_type="normal",
                        next_attempt_at=now,
                        deadline_at=now + timedelta(hours=1),
                    )
                    producer.add(job)
                    await producer.flush()
                    assert await add_devices(producer, job, {71}, now) == {71}
                    await producer.commit()

            await publish("race")
            events.release_bus._on_notification(None, 0, events.ANDROID_CHANNEL, "71")
            events.release_bus._wake_idle()
            assert (await asyncio.wait_for(poll, 2)).status_code == 503
            assert not events.android_waiters
        await engine.dispose()
        await publish("offline")
        await engine.dispose()
        async with sessions() as db:
            rows = (await db.scalars(select(native.Inbox))).all()
            assert len(rows) == 2 and all(r.state == "pending" and r.lease_until is None for r in rows)
            dev = await db.get(MobileDevice, 71)
            items = (await mobile.native_inbox(request(), True, "test", dev, db))["items"]
            assert {x["notification_key"] for x in items} == {"dispatch:race", "dispatch:offline"}
            assert await native.take(db, dev, 71) == []
            for item in items:
                assert await mobile.native_ack(item["id"], "received", dev, db) == {"ok": True}
            assert await native.take(db, dev, 71) == []
            receipts = (await db.scalars(select(PushDispatchDelivery))).all()
            assert len(receipts) == 2 and all(row.received_at for row in receipts)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_native_inbox_backoff_across_restart(monkeypatch):
    # Model the existing NativeInbox.poll algorithm, including immediate
    # repeat for 2xx, 401 revocation and no reliance on Retry-After.
    device = SimpleNamespace(id=11)
    session = AsyncMock(return_value=4)
    monkeypatch.setattr(mobile.svc, "active_device_session", session)
    take = AsyncMock(return_value=[{"id": 14}])
    monkeypatch.setattr(native, "take", take)
    now, pause, revoked, attempts = 0, 2, False, []
    monkeypatch.setattr(events, "installer_draining", lambda: now < 10)
    for _ in range(10):
        attempts.append(now)
        response = await mobile.native_inbox(request(), True, "test", device, None)
        code = getattr(response, "status_code", 200)
        if code == 401:
            revoked = True
            break
        if not 200 <= code < 300:
            assert code == 503 and response.headers["Cache-Control"] == "no-store"
            now += pause
            pause = min(pause * 2, 60)
        elif response["items"]:
            break
        else:
            pause = 2
    assert attempts == [0, 2, 6, 14] and not revoked
    assert response == {"items": [{"id": 14}]} and take.await_count == 1
    assert not events.android_waiters
    monkeypatch.setattr(events, "installer_draining", lambda: True)
    assert await mobile.native_inbox(request(), False, "test", device, None) == response
    session.return_value = None
    with pytest.raises(mobile.HTTPException) as exc:
        await mobile.native_inbox(request(), True, "test", device, None)
    assert exc.value.status_code == 401
