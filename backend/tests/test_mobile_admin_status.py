from datetime import datetime, timezone, timedelta

import pytest

pytest.importorskip("aiosqlite")
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.db.session import Base
from app.models.employee import Employee
from app.models.mobile_device import MobileDevice, MobileAppExemption
from app.models.system_setting import SystemSetting
from app.models.site import Site
from app.models.user import User
from app.models.user_session import UserSession
from app.services import mobile_app_service as svc


@pytest.mark.asyncio
async def test_mobile_status_units_scope_and_revocation():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[
            m.__table__ for m in (Employee, MobileDevice, Site, User, UserSession, MobileAppExemption, SystemSetting)
        ]))
    now = datetime.now(timezone.utc)
    async with async_sessionmaker(engine)() as db:
        for i in (1, 2):
            db.add(Site(id=i, name=str(i), code=str(i)))
        for i in range(1, 6):
            db.add(Employee(id=i, site_id=1 if i < 5 else 2, first_name="فرد", last_name=str(i), personnel_code=str(i)))
            db.add(User(id=i, username=str(i), employee_id=i, password_hash="test"))
        for i, uid, agent in [(1,1,"Android"), (2,2,"Android"), (3,2,"iPhone"), (4,2,"iPhone"), (5,5,"iPhone")]:
            db.add(UserSession(user_id=uid, sid=str(i), user_agent=agent, last_seen_at=now))
        for i, uid, installation, sid, revoked in [(1,1,"a","1",now),(2,1,"a","1",None),(3,1,"b","missing",None),(4,3,"c",None,now)]:
            db.add(MobileDevice(id=i,user_id=uid,employee_id=uid,device_uid=installation,session_sid=sid,
                                token_hash=str(i),created_at=now-timedelta(days=1),revoked_at=revoked))
        await db.commit()
        counts = await svc.count_devices_by_health(db,{1})
        assert counts["active_employees"] == 4 and counts["healthy"] == 0
        assert counts["unhealthy"] == 4 and counts["installed"] == 0
        assert counts["no_install_record"] == 2
        assert [e.id for e,n in await db.execute(svc.admin_platform_employees({1},"iphone"))] == [2]
        assert {e.id: d.id if d else None for e,d,_,_ in await db.execute(
            svc.admin_device_rows({1}))} == {1:3, 2:None, 3:4, 4:None}
        assert (await svc.count_devices_by_health(db,None))["iphone"] == 2
        for i in (5, 6):
            db.add(MobileDevice(id=i, user_id=1, employee_id=1, device_uid=str(i), session_sid="1",
                  token_hash=str(i), created_at=now, status_reported_at=now, perm_notifications=True))
        await db.commit()
        counts = await svc.count_devices_by_health(db, {1})
        assert counts["installed"] == counts["healthy"] == 1 and counts["incomplete"] == 0
        latest = await db.get(MobileDevice, 6)
        latest.status_reported_at = now - timedelta(days=4)
        await db.commit()
        counts = await svc.count_devices_by_health(db, {1})
        assert counts["installed"] == 0 and counts["stale"] == 1
        latest.revoked_at = now
        await db.commit()
        assert (await svc.count_devices_by_health(db, {1}))["healthy"] == 0
    await engine.dispose()
