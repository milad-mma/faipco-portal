"""Integration check. Explicitly opt in on a freshly migrated, disposable local DB."""
import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.mark.asyncio
@pytest.mark.parametrize("delay", [0, 6])
async def test_scheduled_retention(delay, monkeypatch):
    url = os.getenv("RETENTION_TEST_URL")
    if not url:
        pytest.skip("Use a local faipco_retention_test database at migration 173")
    target = make_url(url)
    assert target.host in ("127.0.0.1", "localhost") and target.database == "faipco_retention_test"
    assert not target.query
    from app.services import retention as rt
    from app.api.v1.endpoints import retention as api
    from app.core.deps import require_superuser
    from app.db.session import get_db
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    engine = create_async_engine(url)
    async with engine.connect() as conn:
        outer = await conn.begin()
        factory = async_sessionmaker(conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
        now = datetime.now(timezone.utc).replace(microsecond=0)
        # Keep the exact expiry boundary fixed even if setup crosses a second.
        class FixedClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz)
        monkeypatch.setattr(api, "datetime", FixedClock)

        async def sql(s):
            return await conn.execute(text(s), {"t": now})
        async def ids(table):
            return (await sql(f"SELECT id FROM {table} ORDER BY id")).scalars().all()

        try:
            assert not await ids("presence_sessions")
            await sql("INSERT INTO sites(id,code,name) VALUES (901,'t901','sample'),(902,'t902','sample2')")
            await sql("INSERT INTO users(id,username,password_hash) VALUES (900,'sample','unused')")
            await sql("INSERT INTO employees(id,site_id,personnel_code,first_name,last_name) VALUES (900,901,'1','A','B')")
            await sql("INSERT INTO notices(id,sender_id,title,body) VALUES (900,900,'sample','sample')")
            await sql("INSERT INTO notice_reads(id,notice_id,user_id,read_at) VALUES (900,900,900,'2001-01-01')")
            await sql("INSERT INTO mobile_devices(id,device_uid,token_hash,user_id,created_at) VALUES (900,'sample','sample',900,:t)")
            await sql("""INSERT INTO presence_sessions(id,employee_id,kind,connected_at,disconnected_at,work_shift_end)
                SELECT n,900,k,CAST(:t AS timestamptz)-interval '200 days',
                CAST(:t AS timestamptz)-d*interval '1 day',CAST(:t AS timestamptz)-e*interval '1 day'
                FROM (VALUES (1,'app',16,NULL),(2,'app',15,NULL),(3,'app',NULL,NULL),(4,'gps',190,190),
                    (5,'work_net',32,31),(6,'work_net',32,30),(7,'work_net',32,NULL),
                    (8,'work_net',NULL,33),(9,'work_net',31,-1),(10,'app',1,NULL)) x(n,k,d,e)""")
            await sql("""INSERT INTO android_notification_inbox
                (id,device_id,subscription_id,session_id,event_key,payload,state,expires_at,lease_until)
                SELECT n,900,1,1,'k'||n,'{}'::json,'pending',CAST(:t AS timestamptz)-d*interval '1 day',
                CAST(:t AS timestamptz)+l*interval '1 day' FROM (VALUES
                (1,31,NULL),(2,30,NULL),(3,-1,NULL),(4,50,1)) x(n,d,l)""")
            await sql("UPDATE android_notification_inbox SET created_at=NULL WHERE id=1")
            await sql("""INSERT INTO error_logs(id,first_seen,last_seen,fingerprint,kind,category,message)
                SELECT n,'2001-01-01',CAST(:t AS timestamptz)-d*interval '1 day','x'||n,'http','app','test'
                FROM (VALUES (1,31),(2,1),(3,31)) x(n,d)""")
            await sql("""INSERT INTO error_log_occurrences(id,error_id,occurred_at)
                SELECT n,g,CAST(:t AS timestamptz)-d*interval '1 day'
                FROM (VALUES (1,1,31),(2,2,40),(3,2,1),(4,3,30)) x(n,g,d)""")
            await sql("""INSERT INTO sync_logs(id,site_id,status,started_at,finished_at,warning_message)
                SELECT n,s,CAST(k AS sync_run_status_enum),'2001-01-01',
                CAST(:t AS timestamptz)-d*interval '1 day',w FROM (VALUES
                (1,901,'success',60,NULL),(2,901,'success',40,NULL),(3,902,'success',120,NULL),
                (4,901,'running',NULL,NULL),(5,901,'partial',91,NULL),(6,901,'failed',90,NULL),
                (7,901,'success',99,'warning'),(8,901,'success',70,'warning'),
                (9,901,'failed',100,NULL)) x(n,s,k,d,w)""")
            from app.services.push_dispatch import dispatch_origin, enqueue_event_push
            await conn.execute(text("""INSERT INTO push_dispatch_jobs
                (id,key,origin,user_ids,url,body,priority,notice_type,status,created_at,next_attempt_at,deadline_at,finished_at)
                SELECT -n,'dispatch:test:'||n,CASE WHEN n=8 THEN 'different' ELSE :origin END,
                    '[900]'::json,'/test','body','normal','normal',status,'2001-01-01','2001-01-01',
                    CASE WHEN n=7 THEN now()+interval '1 day' ELSE '2001-01-01' END,
                    CASE WHEN n=9 THEN NULL ELSE '2001-01-01'::timestamptz END
                FROM (VALUES (1,'accepted'),(2,'pending'),(3,'partial'),(4,'accepted'),
                   (5,'accepted'),(6,'expired'),(7,'no_targets'),(8,'accepted'),(9,'accepted'),
                   (10,'no_devices'),(11,'future_status'),(12,'accepted')) x(n,status)"""),
                   {"origin":dispatch_origin()})
            await sql("""INSERT INTO push_dispatch_deliveries
              (id,job_id,subscription_id,session_id,user_id,status,next_attempt_at,opened_at)
              SELECT n,-j,n,1,900,status,'2001-01-01',CASE WHEN j=4 THEN now() ELSE NULL END
              FROM (VALUES (1,1,'accepted'),(2,1,'failed'),(3,3,'pending'),(4,4,'accepted'),
                   (5,5,'accepted'),(6,6,'expired'),(7,3,'accepted'),(8,12,'unknown'),(9,2,'pending')) x(n,j,status)""")
            await sql("UPDATE push_dispatch_jobs SET initialized=true, deadline_at=now()+interval '2 hours', finished_at=NULL WHERE id=-2")
            await sql("UPDATE android_notification_inbox SET event_key='dispatch:test:5' WHERE id=3")
            await sql("UPDATE android_notification_inbox SET event_key='dispatch:test:6' WHERE id=4")
            async def get_session():
                async with factory() as session:
                    yield session
            app = FastAPI()
            app.include_router(api.router)
            app.dependency_overrides[get_db] = get_session
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                assert (await c.get("/presence")).status_code in (401,403)
                app.dependency_overrides[require_superuser] = lambda: True
                cfg = {"portal": {"days": 15, "clock": "13:05"}, "work": {"days": 30, "clock": "14:30"}}
                assert (await c.put("/presence",json={**cfg,"gps":cfg["work"]})).status_code == 422
                for bad in [{"days":0,"clock":"01:00"},{"days":1,"clock":"24:00"}]:
                    assert (await c.put("/presence",json={**cfg,"portal":bad})).status_code == 422
                assert (await c.post("/presence/preview",json=cfg)).status_code == 200
                assert len(await ids("presence_sessions")) == 10
                assert (await c.get("/presence")).json()["portal"]["config"]["clock"] == "02:10"
                assert (await c.put("/presence",json=cfg)).status_code == 200
                assert (await c.get("/presence")).json()["work"]["config"] == cfg["work"]
                assert (await c.get("/android")).json()["android"]["legacy"] == 1
                assert (await c.get("/sync")).status_code == 200
                info = (await c.get("/tracking")).json()
                assert info["dispatch"]["enabled"] is False
                assert info["dispatch"]["eligible"] == 2
                assert info["dispatch"]["eligible_devices"] == 2
                assert info["android"]["config"] == (await c.get("/android")).json()["android"]["config"]
                plan = {k: v["config"] for k,v in info.items()}
                plan["android"]["clock"] = "11:44"
                assert (await c.post("/tracking/preview",json=plan)).status_code == 200
                assert not (await c.get("/tracking")).json()["dispatch"]["enabled"]
                async with factory() as db:
                    assert await rt.run_due(db,"dispatch",now.replace(hour=23,minute=0)) is None
                assert (await c.put("/tracking",json=plan)).json()["dispatch"]["enabled"]
                assert (await c.get("/android")).json()["android"]["config"]["clock"] == "11:44"
                assert (await c.get("/errors")).status_code == 200
            async with factory() as db:
                assert await rt.run_due(db,"portal",now.replace(hour=0,minute=0)) is None
                assert len(await ids("presence_sessions")) == 10
            expected = {"portal":1,"work":1,"android":1,"errors":2,"sync":1,"issues":3,"dispatch":2}
            clock = now.astimezone(rt.TEHRAN).strftime("%H:%M")
            async with factory() as db, db.begin():
                for k, rule in rt.RULES.items():
                    s = await rt.stats(db,k,rule.default.days,now)
                    assert s["eligible"] == expected[k]
                    await rt.store(db,"config."+k,rt.Schedule(days=rule.default.days,clock=clock).model_dump_json())
            # A missed minute must clean actual rows and commit one receipt.
            late = now + timedelta(minutes=delay)
            await rt.tick(factory, late)
            await rt.tick(factory, late + timedelta(minutes=1))
            async with factory() as db:
                report = await api.read("presence", db)
                receipt = report["portal"]["last"]
                assert receipt["catch_up"] == bool(delay) and receipt["removed"] == 1
                assert receipt["at"] == late.isoformat()
            assert await ids("presence_sessions") == [2,3,4,6,7,8,9,10]
            assert await ids("android_notification_inbox") == [2,3,4]
            assert await ids("error_log_occurrences") == [3,4]
            assert await ids("error_logs") == [2,3]
            assert await ids("sync_logs") == [2,3,4,6,8]
            assert await ids("push_dispatch_deliveries") == [3,4,5,6,7,8,9]
            assert (await sql("SELECT id FROM push_dispatch_jobs WHERE status='purged' ORDER BY id")).scalars().all() == [-10,-1]
            assert (await sql("SELECT count(*) FROM push_dispatch_jobs WHERE status='purged' AND (body IS NOT NULL OR user_ids IS NOT NULL OR url<>'')")).scalar_one() == 0
            async with factory() as db, db.begin():
                info = (await api.read("tracking",db))["dispatch"]
                assert info["last"]["devices"] == 2 and info["last"]["removed"] == 2
                assert info["total"] == 9 and info["eligible"] == 0
                from unittest.mock import AsyncMock, patch
                from app.services import push_dispatch as push
                job = await db.get(push.PushDispatchJob, -2)
                provider = AsyncMock(side_effect=[
                    {"results":[{"id":9,"status":"failed"}]},
                    {"results":[{"id":9,"status":"sent"}]},
                ])
                with patch.object(push,"current_audience",AsyncMock(return_value={900})), \
                     patch.object(push.PushService,"notify_users",provider):
                    await push.process_job(db,job,now)
                    assert job.status == "pending" and job.next_attempt_at > now
                    await push.process_job(db,job,job.next_attempt_at+timedelta(seconds=1))
                    assert job.status == "accepted" and provider.await_count == 2
                    assert provider.await_args.kwargs["session_bindings"] == {9:1}
                await enqueue_event_push(db,[900],"/test",event_key="dispatch:test:1")
                assert (await sql("SELECT status FROM push_dispatch_jobs WHERE key='dispatch:test:1'")).scalar_one() == "purged"
                await enqueue_event_push(db,[900],"/test",event_key="dispatch:fresh")
                assert (await sql("SELECT status FROM push_dispatch_jobs WHERE key='dispatch:fresh'")).scalar_one() == "pending"
            assert await ids("notice_reads") == [900]
            async with factory() as db:
                for k in expected:
                    assert await rt.run_due(db,k,now) is None
                assert (await api.read("errors",db))["errors"]["last"]["groups"] == 1
        finally:
            await outer.rollback()
    await engine.dispose()


def test_retention_missed_slots_and_activation():
    from app.services import retention as rt
    now = datetime(2026, 12, 15, 1, 30, tzinfo=rt.TEHRAN)
    assert rt.due_slot({}, "portal", now) is None
    values = {"retention.last.portal": '{"slot":"2026-12-10 02:10"}'}
    assert rt.due_slot(values, "portal", now).strftime("%F %R") == "2026-12-14 02:10"
    values["retention.since.portal"] = "2026-12-14 05:00"
    assert rt.due_slot(values, "portal", now) is None
    late = now + timedelta(hours=4)
    assert rt.due_slot(values, "portal", late).strftime("%F %R") == "2026-12-15 02:10"
    assert rt.due_slot({}, "dispatch", late) is None
    values["retention.last.portal"] = '{"slot":"2026-12-15 02:10"}'
    assert rt.due_slot(values, "portal", late) is None
