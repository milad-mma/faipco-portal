from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
pytest.importorskip("aiosqlite")
from sqlalchemy import event, update, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.db.session import Base
from app.models.push_dispatch import PushDispatchDelivery, PushDispatchJob
from app.models.employee import Employee
from app.models.mobile_device import MobileDevice
from app.models.system_setting import SystemSetting
from app.models.site import Site
from app.models.user import User
from app.models.user_session import UserSession
from app.services import android_delivery as native
from app.services.push_service import eligible_subscriptions
from app.models.push_subscription import PushSubscription


@pytest.mark.asyncio
async def test_session_priority_and_receipt(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    @event.listens_for(engine.sync_engine, "connect")
    def notify(conn, _):
        conn.create_function("pg_notify", 2, lambda *_: 0)
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[
            m.__table__ for m in (Employee, MobileDevice, Site, User, UserSession,
                                  SystemSetting, PushSubscription, native.Inbox, PushDispatchDelivery, PushDispatchJob)]))
    now = datetime.now(timezone.utc)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(native, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(native, "now", lambda: now.replace(tzinfo=None))
    async with sessions() as db:
        device = MobileDevice(id=1, user_id=1, employee_id=1, device_uid="d", session_sid="app",
                              token_hash="h", created_at=now, perm_notifications=True, app_version_code=10010)
        db.add_all([Site(id=1, name="s", code="1"), device,
                    Employee(id=1, site_id=1, first_name="a", last_name="b", personnel_code="1", is_enabled=True),
                    User(id=1, employee_id=1, username="u", password_hash="h"),
                    SystemSetting(key="mobile_app_feature_enabled", value="true")])
        for i, sid in enumerate(["app", "browser"], 1):
            db.add(UserSession(id=i, user_id=1, sid=sid, client_app="android" if i == 1 else None,
                               created_at=now, last_seen_at=now))
            db.add(PushSubscription(user_id=1, session_id=i, endpoint="https://"+sid,
                                    auth="a", p256dh="b", client_ready=True))
        await db.commit()

        async def routes():
            return {s.endpoint for s in await db.scalars(eligible_subscriptions({1}))}

        assert await routes() == {"https://browser"}
        app = await db.get(UserSession, 1)
        app.created_at = now - timedelta(seconds=20)
        await db.commit()
        assert await routes() == {"https://browser", "https://app"}
        assert await native.register_transport(db, device, 1)
        assert not await native.register_transport(db, device, 1)
        await db.commit()
        assert await routes() == {"https://browser", "android:1:1"}
        # Previous app session + new install + Samsung PWA + independent desktop.
        from app.services.push_dispatch import add_devices
        browser = await db.get(UserSession, 2)
        browser.user_agent = "Chrome Windows"
        samsung = UserSession(id=3, user_id=1, sid="pwa", user_agent="Android SamsungBrowser/22",
                              created_at=now, last_seen_at=now)
        second = UserSession(id=4, user_id=1, sid="app2", client_app="android",
                             created_at=now, last_seen_at=now)
        newer = MobileDevice(id=2, user_id=1, employee_id=1, device_uid="d2", session_sid="app2",
                             token_hash="h2", created_at=now+timedelta(seconds=1),
                             perm_notifications=True, app_version_code=10011)
        db.add_all([samsung, second, newer,
                    PushSubscription(user_id=1, session_id=3, endpoint="https://pwa",
                                     auth="a", p256dh="b", client_ready=True)])
        await db.flush()
        assert await native.register_transport(db, newer, 4)
        await db.commit()
        assert await routes() == {"https://browser", "android:2:4"}
        job = PushDispatchJob(id=1, key="dispatch:notice:375:resend", notice_id=375, origin="test",
                              url="/notices/375", body="test", priority="normal", notice_type="normal",
                              next_attempt_at=now, deadline_at=now+timedelta(days=1))
        db.add(job)
        await db.flush()
        assert await add_devices(db, job, {1}, now) == {1}
        assert await add_devices(db, job, {1}, now) == {1}
        await db.commit()
        staged = (await db.scalars(select(native.Inbox))).one()
        assert (staged.device_id, staged.session_id, staged.state) == (2, 4, "pending")
        assert staged.payload["session_marker"] == "app2"
        assert staged.payload["url"] == "/notices/375" and staged.payload["receipt_token"]
        assert set(await db.scalars(select(PushDispatchDelivery.session_id))) == {2, 4}
        second.revoked_at = now
        await db.commit()
        assert await routes() == {"https://browser", "android:1:1"}
        samsung.revoked_at = now
        await db.commit()
        sub = await db.scalar(eligible_subscriptions({1}).where(PushSubscription.session_id == 1))
        await db.commit()

        async def sleep(seconds):
            assert seconds == 5
            async with sessions() as worker:
                await worker.execute(update(native.Inbox).where(native.Inbox.event_key == "received").values(state="native"))
                await worker.commit()

        monkeypatch.setattr(native, "asyncio", SimpleNamespace(sleep=sleep))
        assert await native.offer(sub, {"notification_key":"received"}, 60) == ("accepted", None)
        # A late provider pass must skip the five-second wait and fallback.
        async def unexpected_wait(seconds):
            pytest.fail("already confirmed")
        monkeypatch.setattr(native, "asyncio", SimpleNamespace(sleep=unexpected_wait))
        assert await native.offer(sub, {"notification_key":"received"}, 60) == ("accepted", None)
        monkeypatch.setattr(native, "asyncio", SimpleNamespace(sleep=sleep))
        row, backup = await native.offer(sub, {"notification_key":"timeout"}, 60)
        assert backup.endpoint == "https://app"
        await native.finish_web(row, True)
        assert (await db.get(native.Inbox, row)).state == "web"
        device.perm_notifications = False
        await db.commit()
        assert await routes() == {"https://browser", "https://app"}
        app.revoked_at = now
        await db.commit()
        assert await routes() == {"https://browser"}
    await engine.dispose()
