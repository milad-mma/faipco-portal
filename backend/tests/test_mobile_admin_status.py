from datetime import datetime, timezone, timedelta

import pytest

pytest.importorskip("aiosqlite")
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.db.session import Base
from app.models.employee import Employee
from app.models.mobile_device import MobileDevice
from app.models.site import Site
from app.models.user import User
from app.models.user_session import UserSession
from app.services import mobile_app_service as svc


@pytest.mark.asyncio
async def test_mobile_status_units_scope_and_revocation():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[
            m.__table__ for m in (Employee, MobileDevice, Site, User, UserSession)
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
        assert counts == dict(active_employees=4, healthy=1, unhealthy=3, installed=3, iphone=1, no_install_record=1)
        assert [(e.id) for e,n in await db.execute(svc.admin_platform_employees({1},"iphone"))] == [2]
        assert {d.id:bool(linked) for e,d,n,linked in await db.execute(svc.admin_installation_rows({1}))} == {2:True,3:False,4:False}
        assert (await svc.count_devices_by_health(db,None))["iphone"] == 2
    await engine.dispose()
