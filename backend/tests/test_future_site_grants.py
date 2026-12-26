"""I10. Transaction rolled back on a disposable, freshly migrated PostgreSQL instance."""
import os

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.api.v1.endpoints import users, employees
from app.core.site_access import get_accessible_site_ids, get_birthday_site_ids, get_sites_with_permission
from app.models.employee import Employee
from app.models.site import Site
from app.models.user import User, Role, Permission, RolePermission, UserPermission, UserRole
from app.repositories.user_repository import UserRepository
from app.schemas.user_management import AssignRoleIn, DirectPermissionGrantIn, DirectPermissionsIn, RoleUpdateIn


def test_scope_is_explicit():
    for bad in [{}, {"site_ids":[]}, {"site_ids":None}, {"site_ids":[1],"include_future_sites":True},
                {"site_ids":[],"include_future_sites":"true"}]:
        with pytest.raises(ValidationError):
            AssignRoleIn(role_id=1, **bad)
    for bad in [{}, {"site_ids":[]}, {"site_ids":[1],"include_future_sites":True}]:
        with pytest.raises(ValidationError):
            DirectPermissionGrantIn(permission_id=1, **bad)


@pytest.mark.asyncio
async def test_current_future_and_legacy_lifecycle():
    url = os.getenv("I10_URL")
    if not url:
        pytest.skip("Requires I10_URL on an empty local faipco_i10_test database")
    target = make_url(url)
    assert target.host == "127.0.0.1" and target.database == "faipco_i10_test" and not target.query
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            outer = await conn.begin()
            try:
                async with AsyncSession(bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint") as db:
                    await check_lifecycle(db)
            finally:
                await outer.rollback()
    finally:
        await engine.dispose()


async def check_lifecycle(db):
    assert await db.scalar(select(Site.id)) is None
    a, b = [Site(name=k, code=k, is_active=k=="A") for k in "AB"]
    view, birthdays = [await db.scalar(select(Permission).where(Permission.code==code))
                       for code in ("employees.view","birthdays.view")]
    manage = Permission(code="users.manage")
    role = Role(name="i10-view")
    db.add_all([a,b,manage,role])
    await db.flush()
    emp = [Employee(first_name="i10", last_name=str(n), personnel_code=str(n), site_id=a.id)
           for n in range(9)]
    db.add_all(emp)
    await db.flush()
    actors = [User(username="i10-"+str(n), password_hash="disabled", employee_id=e.id, is_superuser=n==0)
              for n,e in enumerate(emp)]
    admin, manager, finite, future, old, birthday, role_current, role_future, legacy_role = actors
    db.add_all(actors)
    await db.flush()
    ids = [a.id,b.id]
    legacy = UserPermission(user_id=old.id, permission_id=view.id, site_id=None, granted_by_user_id=admin.id)
    previous = UserRole(user_id=legacy_role.id,role_id=role.id,site_id=None)
    db.add_all([legacy, previous, RolePermission(role_id=role.id,permission_id=view.id),
                UserPermission(user_id=birthday.id, permission_id=birthdays.id, site_id=b.id)])
    for sid in ids:
        for pid in (manage.id,view.id,birthdays.id):
            db.add(UserPermission(user_id=manager.id,site_id=sid,permission_id=pid))
    await db.commit()
    assert await get_sites_with_permission(db,manager,manage.code) is None
    repo = UserRepository(db)

    async def put(actor, recipient, rows):
        snapshot = await employees.list_employee_permissions(recipient.employee_id,db,actor)
        payload = DirectPermissionsIn(revision=snapshot["revision"],grants=rows)
        return await employees.replace_employee_permissions(recipient.employee_id,payload,db,actor)

    async def denied(call, code=403):
        with pytest.raises(HTTPException) as result:
            await call
        assert result.value.status_code == code

    finite_grant = dict(permission_id=view.id,site_ids=ids)
    permanent = dict(permission_id=view.id,site_ids=None,include_future_sites=True)
    permanent_role = AssignRoleIn(role_id=role.id,site_ids=[],include_future_sites=True)
    await denied(put(manager,future,[permanent]))
    await denied(put(manager,future,[dict(permission_id=view.id,site_ids=None)]))
    await denied(put(admin,future,[dict(permission_id=view.id,site_ids=None)]),400)
    await denied(users.assign_role(role_future.id,permanent_role,db,manager))
    await denied(employees.assign_role_to_employee(role_future.employee_id,permanent_role,db,manager))
    detail = await users.get_role_detail(role.id,db,manager)
    edit = RoleUpdateIn(name=role.name,revision=detail.revision,permission_ids=[view.id,birthdays.id])
    await denied(users.update_role(role.id,edit,db,manager))
    assert not await repo.get_permission_codes(future.id,a.id)
    assert not await repo.get_permission_codes(role_future.id,a.id)

    await put(manager,finite,[finite_grant])
    await put(admin,future,[permanent])
    await put(manager,old,[dict(permission_id=birthdays.id,site_ids=[a.id])])
    await put(admin,old,[permanent,dict(permission_id=birthdays.id,site_ids=[a.id])])
    await users.assign_role(role_current.id,AssignRoleIn(role_id=role.id,site_ids=ids),db,manager)
    await employees.assign_role_to_employee(role_future.employee_id,permanent_role,db,admin)
    assert await users.assign_role(role_future.id,permanent_role,db,admin) == []
    assert set(await db.scalars(select(UserPermission.site_id).where(UserPermission.user_id==finite.id))) == set(ids)
    assert set(await db.scalars(select(UserRole.site_id).where(UserRole.user_id==role_current.id))) == set(ids)
    c = Site(name="C",code="C")
    db.add(c)
    await db.commit()
    for person in (finite,role_current,manager):
        assert await get_sites_with_permission(db,person,view.code) == set(ids)
        assert view.code not in await repo.get_permission_codes(person.id,c.id)
    for person in (future,role_future,old,legacy_role):
        assert view.code in await repo.get_permission_codes(person.id,c.id)
    assert await get_accessible_site_ids(db,birthday) == {a.id}
    assert await get_birthday_site_ids(db,birthday) == set(ids)
    await denied(put(manager,finite,[dict(permission_id=view.id,site_ids=[c.id])]))
    await put(admin,finite,[dict(permission_id=view.id,site_ids=[a.id,c.id])])
    await put(manager,finite,[])
    assert await get_sites_with_permission(db,finite,view.code) == {c.id}
    await db.refresh(legacy)
    await db.refresh(previous)
    assert legacy.site_id is None and legacy.granted_by_user_id == admin.id
    assert previous.site_id is None and previous.role_id == role.id
