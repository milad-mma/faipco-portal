"""Integration checks with signed receipts and local database, no network providers."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
pytest.importorskip("aiosqlite")
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.db.session import Base
from app.models.push_dispatch import AndroidNotification as Inbox, PushDispatchDelivery as Delivery, PushDispatchJob as Job, OfficePushReceipt
from app.models.office_automation import OaNotificationOutbox as Office
from app.models.mobile_device import MobileDevice
from app.models.user_session import UserSession
from app.services.mobile_app_service import previous_owners
from app.services.push_receipts import issue_receipt, record_receipt
from app.api.v1.endpoints.notification_tracking import add_transport
from app.services.push_dispatch import DEFERRED_MODULES

NOW = datetime.now(timezone.utc)


async def setup():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[
            m.__table__ for m in (Inbox, Delivery, Job, OfficePushReceipt, Office, UserSession, MobileDevice)]))
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@pytest.mark.asyncio
async def test_previous_device_requires_same_user_installation_and_employee():
    engine, sessions = await setup()
    async with sessions() as db:
        for i, uid, employee, installation in [(1,1,1,"phone"), (2,1,1,"phone"), (3,2,1,"phone"),
                                                 (4,1,2,"phone"), (5,1,1,"other")]:
            db.add(MobileDevice(id=i,user_id=uid,employee_id=employee,device_uid=installation,
                                token_hash=str(i),created_at=NOW,revoked_at=None if i == 1 else NOW))
        await db.commit()
        assert await previous_owners(db, await db.get(MobileDevice, 1)) == [2]
    await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["web","native","fallback"])
@pytest.mark.parametrize("module",sorted(DEFERRED_MODULES | {"notice","office"}))
async def test_receipt_click_and_history_after_inbox_cleanup(route,module):
    engine, sessions = await setup()
    key = "letter:42" if module == "office" else f"dispatch:{module}:42:1:created"
    sub = SimpleNamespace(user_id=1,session_id=2,id=3)
    phone = SimpleNamespace(id=4,user_id=1,manufacturer="Test",model="A",app_version_name="1.0.10")
    async with sessions() as db:
        db.add(UserSession(id=2,user_id=1,sid="test",user_agent="Android SamsungBrowser/22.0",last_seen_at=NOW))
        if module == "office":
            db.add(Office(id=1,key=key,payload={}))
            table = OfficePushReceipt
        else:
            db.add(Job(id=1,key=key,origin="demo",url="/notices",priority="normal",notice_type="normal",
                       next_attempt_at=NOW,deadline_at=NOW+timedelta(days=1)))
            db.add(Delivery(id=1,job_id=1,subscription_id=3,session_id=2,user_id=1,next_attempt_at=NOW))
            table = Delivery
        if route != "web":
            row = Inbox(device_id=4,subscription_id=3,session_id=2,event_key=key,payload={},
                        state="native" if route=="native" else "web_showing",expires_at=NOW+timedelta(hours=1))
            db.add(row)
        await db.commit()
        token = issue_receipt(key,sub)
        assert not await record_receipt(db,"bad"+token,False)
        assert await record_receipt(db,token,False,native=phone if route=="native" else None)
        first = await db.scalar(select(table))
        assert first.received_at and first.opened_at is None and first.receipt_route == route
        if route != "web":
            await db.delete(row)
            await db.commit()
        assert await record_receipt(db,token,True,native=phone if route=="native" else None)
        await db.refresh(first)
        assert first.opened_at and first.receipt_route == route
        result={"items":[{"user_id":1,"subscription_id":3,"session_id":2,"received_at":first.received_at,
                          "receipt_route":first.receipt_route,"receipt_device":first.receipt_device}]}
        await add_transport(db,result,key)
        item=result["items"][0]
        assert item["transport"] == {"native":"اپ اندروید","web":"وب‌پوش","fallback":"وب‌پوش پشتیبان"}[route]
        assert ("Test A" if route=="native" else "Samsung Internet") in item["device_label"]
    await engine.dispose()


@pytest.mark.asyncio
async def test_native_exception_does_not_lose_peer_result(monkeypatch):
    from unittest.mock import AsyncMock
    from app.services import android_delivery
    from app.services.push_service import PushService
    subscriptions = [(SimpleNamespace(id=n,user_id=n,session_id=n,native_device_id=n),str(n)) for n in (1,2)]
    db = SimpleNamespace(execute=AsyncMock(side_effect=[
        SimpleNamespace(all=lambda:subscriptions), SimpleNamespace(all=lambda:[])]))
    async def offer(sub, payload, ttl):
        if sub.id == 1:
            raise OSError()
        return "accepted", None
    monkeypatch.setattr(android_delivery, "offer", offer)
    result = await PushService(db).notify_users({1,2}, body="test", return_stats=True,
        session_bindings={1:1,2:2},notification_key="dispatch:test:1")
    assert result["sent"] == result["failed"] == 1
    assert {row["id"]:row["status"] for row in result["results"]} == {1:"failed",2:"sent"}


@pytest.mark.asyncio
async def test_unconfirmed_people_counts_one_person_with_two_devices_once():
    from app.models.employee import Employee
    from app.models.user import User
    from app.api.v1.endpoints.notification_tracking import unconfirmed_people
    engine, sessions = await setup()
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[Employee.__table__, User.__table__]))
    async with sessions() as db:
        for i in range(1,4):
            db.add(Employee(id=i,site_id=1,first_name="test",last_name="person",personnel_code=str(i)))
            db.add(User(id=i,employee_id=i,username=str(i),password_hash="test"))
        for i,user in [(1,1),(2,1),(3,2)]:
            db.add(Delivery(id=i,job_id=1,subscription_id=i,session_id=i,user_id=user,
                            received_at=NOW if i==1 else None,next_attempt_at=NOW))
        await db.commit()
        data = await unconfirmed_people(db,"dispatch",1,[1,2,3],"",0)
        assert data["confirmed"] == 1 and data["unconfirmed"] == 2
        assert [p["user_id"] for p in data["items"]] == [2,3]
        data = await unconfirmed_people(db,"dispatch",1,[1,2,3],"۳",0)
        assert data["confirmed"] == 0 and data["unconfirmed"] == 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_running_app_can_claim_before_web_display_but_not_after(monkeypatch):
    from app.services import android_delivery as native
    from unittest.mock import AsyncMock
    monkeypatch.setattr(native,"still_allowed",AsyncMock(return_value=True))
    monkeypatch.setattr(native,"now",lambda: NOW.replace(tzinfo=None))
    engine, sessions = await setup()
    monkeypatch.setattr(native, "AsyncSessionLocal", sessions)
    async with sessions() as db:
        for index,state in enumerate(("web","sending_web","web_showing","web_seen","native"),1):
            db.add(Inbox(id=index,device_id=1,session_id=2,subscription_id=4,event_key=str(index),
                         payload={},state=state,expires_at=NOW+timedelta(days=1),
                         lease_until=NOW+timedelta(minutes=1) if state=="web_showing" else None))
        await db.commit()
        device=SimpleNamespace(id=1,user_id=1)
        assert not await native.take(db,device,8)
        assert [x["id"] for x in await native.take(db,device,2)] == [1,2]
        assert not await native.take(db,device,2)
        await native.finish_web(2,True)
        assert (await db.get(Inbox,2)).state == "offered"
    await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("old_state", ["pending", "not_accepted"])
@pytest.mark.parametrize("other", [None, "failed", "pending"])
async def test_click_alone_confirms_only_matching_delivery(old_state, other):
    engine, sessions = await setup()
    key = "dispatch:notice:377:resend"
    sub = SimpleNamespace(user_id=1, session_id=2, id=3)
    phone = SimpleNamespace(id=4,user_id=1,manufacturer="Test",model="A",app_version_name="1")
    async with sessions() as db:
        job = Job(id=1,key=key,origin="demo",url="/notices/377",priority="normal",notice_type="normal",
                  next_attempt_at=NOW, deadline_at=NOW+timedelta(days=1), status=old_state,
                  target_count=2 if other else 1, initialized=True, last_error="unaccepted_targets_or_devices")
        row = Delivery(id=1,job_id=1,subscription_id=3,session_id=2,user_id=1,next_attempt_at=NOW,
                       attempts=4, status="ineligible" if old_state=="not_accepted" else "pending",
                       last_error="recipient_or_notice_changed")
        db.add_all([row,job])
        if other:
            db.add(Delivery(id=2,job_id=1,subscription_id=5,session_id=6,user_id=7,next_attempt_at=NOW,status=other))
        await db.commit()
        token = issue_receipt(key,sub)
        assert await record_receipt(db, token, True, native=phone)
        await db.refresh(row)
        await db.refresh(job)
        assert row.received_at == row.opened_at and row.received_at is not None
        assert row.status == "accepted" and not row.last_error and row.attempts == 4
        if not other:
            assert job.status == "accepted" and not job.last_error
        elif other == "failed":
            assert job.status == "partial"
        else:
            assert job.status == old_state
        if other:
            assert (await db.get(Delivery,2)).status == other
    await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["web", "native", "fallback"])
@pytest.mark.parametrize("initial,other,expected", [
    ("failed", None, "sent"), ("skipped", None, "sent"), ("pending", None, "sent"),
    ("failed", "failed", "partial"), ("pending", "remaining", "pending"),
    ("failed", "remaining", "partial"), ("pending", "stale", "partial")])
async def test_office_click_confirms_exact_device_without_reopening(route,initial,other,expected):
    engine, sessions = await setup()
    key = "new_letter:5:1:"
    sub = SimpleNamespace(user_id=1, session_id=2, id=3)
    phone = SimpleNamespace(id=4,user_id=1,manufacturer="Test",model="A",app_version_name="1")
    tracking = dict(bindings={"3":2, "5":6}, recipient_user_ids=[1], sent=[],
                    remaining=[], stale=[], failed=[])
    tracking["remaining" if initial=="pending" else "failed"].append(3)
    if other:
        tracking[other].append(5)
    async with sessions() as db:
        event = Office(id=1,key=key,payload={"_delivery":tracking, "employee_id":1},
                       status=initial,attempts=4,last_error="recipient_or_letter_changed")
        db.add(event)
        db.add(UserSession(id=2,user_id=1,sid="test",user_agent="Android",last_seen_at=NOW))
        if route == "fallback":
            db.add(Inbox(device_id=4,subscription_id=3,session_id=2,event_key=key,payload={},
                         state="web_showing",expires_at=NOW+timedelta(days=1)))
        await db.commit()
        for opened in (True,False,True):
            assert await record_receipt(db,issue_receipt(key,sub),opened,native=phone if route=="native" else None)
        await db.refresh(event)
        receipt = (await db.scalars(select(OfficePushReceipt))).one()
        assert receipt.received_at and receipt.opened_at and receipt.receipt_route == route
        assert not receipt.needs_reconcile
        assert event.status == expected and event.attempts == 4
        d = event.payload["_delivery"]
        assert d["sent"] == [3] and 3 not in (d["remaining"]+d["stale"]+d["failed"])
        if expected == "sent":
            assert event.last_error is None
        elif expected == "pending":
            assert d["remaining"] == [5]
        else:
            assert 5 in (d["failed"]+d["stale"]) and not d["remaining"]
    await engine.dispose()


def test_office_never_promotes_wrong_binding_or_user():
    from app.core.oa_receipt_v181 import confirmed_delivery
    payload = {"_delivery":dict(bindings={"3":2}, recipient_user_ids=[1], failed=[3])}
    for evidence in [(3,9,1), (3,2,7), (4,2,1)]:
        assert confirmed_delivery(payload, "failed", [evidence]) is None
    assert confirmed_delivery({}, "skipped", [(3,2,1)]) is None
