"""Integration check. Explicitly opt in on a freshly migrated, disposable local DB."""
import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.mark.asyncio
async def test_scheduled_retention():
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
                assert (await c.get("/errors")).status_code == 200
            async with factory() as db:
                assert await rt.run_due(db,"portal",now.replace(hour=0,minute=0)) is None
                assert len(await ids("presence_sessions")) == 10
            expected = {"portal":1,"work":1,"android":1,"errors":2,"sync":1,"issues":3}
            clock = now.astimezone(rt.TEHRAN).strftime("%H:%M")
            async with factory() as db, db.begin():
                for k, rule in rt.RULES.items():
                    s = await rt.stats(db,k,rule.default.days,now)
                    assert s["eligible"] == expected[k]
                    await rt.store(db,"config."+k,rt.Schedule(days=rule.default.days,clock=clock).model_dump_json())
            await rt.tick(factory,now)
            assert await ids("presence_sessions") == [2,3,4,6,7,8,9,10]
            assert await ids("android_notification_inbox") == [2,3,4]
            assert await ids("error_log_occurrences") == [3,4]
            assert await ids("error_logs") == [2,3]
            assert await ids("sync_logs") == [2,3,4,6,8]
            assert await ids("notice_reads") == [900]
            async with factory() as db:
                for k in expected:
                    assert await rt.run_due(db,k,now) is None
                assert (await api.read("errors",db))["errors"]["last"]["groups"] == 1
        finally:
            await outer.rollback()
    await engine.dispose()
