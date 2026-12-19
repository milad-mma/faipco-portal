"""Network-independent checks for the internal browser transport and external retry."""
from datetime import timedelta
from types import SimpleNamespace
import pytest
from app.services import push_service, push_dispatch
from app.services.push_backoff import ProviderBackoff
from app.services.release_events import ReleaseBus


def test_private_inbox_wakeup_no_content_or_cross_account():
    bus = ReleaseBus()
    a, b, c = bus.subscribe(7), bus.subscribe(17), bus.subscribe(7)
    bus.unsubscribe(c)
    bus._on_notification(None, 0, "faipco_web_pending", "7,8,90")
    assert a.get_nowait() == {"type":"portal.push_pending"}
    assert b.empty() and c.empty()


def test_deferred_provider_does_not_spend_retry_or_exceed_deadline():
    now = push_dispatch.utcnow()
    row = SimpleNamespace(status="pending", attempts=5)
    push_dispatch.apply_delivery_result(row, "deferred", now, now+timedelta(seconds=4), retry_after=20)
    assert row.attempts == 5 and row.next_attempt_at == now+timedelta(seconds=4)
    assert row.status == "pending" and row.last_error == "provider_backoff"


@pytest.mark.asyncio
async def test_external_outage_one_probe_and_independent_provider(monkeypatch):
    clock = [0]
    circuit = ProviderBackoff(lambda:clock[0])
    monkeypatch.setattr(push_service,"providers",circuit)
    monkeypatch.setattr(push_service,"settings",SimpleNamespace(
        VAPID_PRIVATE_KEY="fake", VAPID_CLAIMS_EMAIL="test@example.com", REFRESH_TOKEN_EXPIRE_DAYS=7))
    sub = SimpleNamespace(id=1, session_id=3, user_id=7, p256dh="dummy",auth="dummy",
                          endpoint="https://fcm.googleapis.com/fcm/send/mock")
    class Session:
        async def execute(self, query):
            return SimpleNamespace(all=lambda: [(sub,"s")] if "JOIN user_sessions" in str(query) else [])
    calls = []
    def send(**kwargs):
        calls.append(kwargs["subscription_info"]["endpoint"])
        if clock[0]==0 and "googleapis" in calls[-1]:
            raise TimeoutError()
    monkeypatch.setattr(push_service,"send_webpush",send)
    async def attempt():
        res = await push_service.PushService(Session()).notify_users({7},body="test",return_stats=True)
        return res["results"][0]["status"]
    assert await attempt()=="failed"
    assert await attempt()=="failed"
    assert await attempt()=="deferred" and len(calls)==2
    old = sub.endpoint
    sub.endpoint="https://web.push.apple.com/example"
    assert await attempt()=="sent"
    sub.endpoint=old
    assert await attempt()=="deferred"
    clock[0]=11
    assert await attempt()=="sent"
    assert await attempt()=="sent"
    assert len(calls)==5


@pytest.mark.asyncio
async def test_local_inbox_session_audience_and_receipts(monkeypatch):
    pytest.importorskip("aiosqlite")
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker,create_async_engine
    from app.db.session import Base
    from app.services.local_push import pending_web
    from app.services.push_receipts import record_receipt
    from app.services import oa_notification_outbox as oa
    from app.models.employee import Employee
    from app.models.office_automation import OaNotificationOutbox as Office,OaNotificationPref
    from app.models.push_dispatch import PushDispatchDelivery as Delivery, PushDispatchJob as Job, OfficePushReceipt, AndroidNotification
    from app.models.push_subscription import PushSubscription
    from app.models.user_session import UserSession
    from app.models.user import User
    from app.models.system_setting import SystemSetting
    from app.models.mobile_device import MobileDevice
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        tables=[Employee,User,UserSession,PushSubscription,SystemSetting,MobileDevice,Office,
                OaNotificationPref,Job,Delivery,OfficePushReceipt,AndroidNotification]
        await conn.run_sync(lambda sync:Base.metadata.create_all(sync,tables=[m.__table__ for m in tables]))
    now=push_dispatch.utcnow()
    endpoint="https://fcm.googleapis.com/fcm/send/mock"
    async with async_sessionmaker(engine,expire_on_commit=False)() as db:
        user=User(id=1,username="mock",password_hash="test")
        sub=PushSubscription(id=3,user_id=1,session_id=2,endpoint=endpoint,p256dh="mock",auth="test",client_ready=True)
        job=Job(id=1,key="dispatch:generic:test",origin=push_dispatch.dispatch_origin(),priority="normal",
                user_ids=[1],target_count=1,initialized=True,notice_type="normal",body="demo",url="/notices",next_attempt_at=now,
                deadline_at=now+timedelta(days=1))
        row=Delivery(id=1,job_id=1,subscription_id=3,user_id=1,session_id=2,next_attempt_at=now)
        office=Office(id=1,key="referral:8:1:",payload=dict(
            url="/automation/letters/8",site_id=1,employee_id=1,event="referral",
            _delivery=dict(bindings={"3":2},remaining=[3],recipient_user_ids=[1])))
        db.add_all([user,sub,job,row,office,UserSession(id=2,sid="s",user_id=1,last_seen_at=now)])
        await db.commit()
        async def recipient(db,p):
            return {1},"automation.confidential",{}
        async def render(*args,**kw):
            return "confidential"
        monkeypatch.setattr(oa,"_current_recipient",recipient)
        monkeypatch.setattr(oa.notification_templates,"render",render)
        assert not (await pending_web(db,user,"other",endpoint))["items"]
        assert not (await pending_web(db,user,"s",endpoint+"X"))["items"]
        items=(await pending_web(db,user,"s",endpoint))["items"]
        assert [x["url"] for x in items]==["/notices","/automation/letters/8"]
        assert items[1]["body"]=="confidential"
        for item in items:
            assert not await record_receipt(db,"bad"+item["receipt_token"],False)
            assert await record_receipt(db,item["receipt_token"],True)
        assert not (await pending_web(db,user,"s",endpoint))["items"]
        await db.refresh(row)
        assert row.receipt_route=="local" and row.received_at and row.opened_at
        assert (await db.scalar(select(OfficePushReceipt))).receipt_route=="local"
        await db.refresh(office)
        assert office.status=="sent"
    await engine.dispose()
