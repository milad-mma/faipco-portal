"""Use only a disposable local faipco_i09_test database at head."""
import asyncio
import os
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.v1.endpoints import users, employees
from app.models.employee import Employee, Department
from app.models.site import Site
from app.models.user import User, UserPermission, Role, Permission, RolePermission, UserRole
from app.schemas.user_management import BulkAssignRoleIn, BulkApplyIn, RoleUpdateIn, DirectPermissionsIn


def test_incomplete_edits_rejected():
    for model, payload in [(RoleUpdateIn, dict(name="test", permission_ids=[])),
                           (RoleUpdateIn, dict(name="test", revision="a"*64)),
                           (DirectPermissionsIn, dict(revision="a"*64)),
                           (BulkApplyIn, dict(role_id=1, site_id=1))]:
        with pytest.raises(ValidationError):
            model(**payload)


@pytest.mark.asyncio
async def test_two_writers_and_exact_scope():
    url = os.getenv("I09_URL")
    if not url:
        pytest.skip("Requires I09_URL pointing to disposable local faipco_i09_test")
    parsed = make_url(url)
    assert parsed.host == "127.0.0.1" and parsed.database == "faipco_i09_test" and not parsed.query
    engine = create_async_engine(url)
    session = async_sessionmaker(engine, expire_on_commit=False)
    tag = uuid4().hex[:12]
    try:
        async with session() as db:
            a, b = [Site(name=tag+k, code=tag+k) for k in "ab"]
            admin, second, manager, target, other = [
                User(username=tag+k, password_hash="disabled", is_superuser=k in "12") for k in "12345"]
            role = Role(name=tag)
            p, q = [Permission(code=tag+"."+k) for k in "pq"]
            db.add_all([a,b,admin,second,manager,target,other,role,p,q])
            await db.flush()
            manage = await db.scalar(select(Permission).where(Permission.code == "users.manage"))
            if not manage:
                manage = Permission(code="users.manage")
                db.add(manage)
                await db.flush()
            unit = Department(name=tag, code=tag, site_id=b.id)
            first, replacement = [Employee(first_name="test", last_name=tag, personnel_code=tag+k,
                                           site_id=a.id, is_active=k=="1") for k in "12"]
            db.add_all([first, replacement, unit, RolePermission(role_id=role.id, permission_id=p.id),
                        UserPermission(user_id=manager.id, permission_id=manage.id, site_id=a.id),
                        UserPermission(user_id=target.id, permission_id=p.id, site_id=a.id),
                        UserPermission(user_id=target.id, permission_id=p.id, site_id=b.id)])
            await db.flush()
            target.employee_id, other.employee_id = first.id, replacement.id
            await db.commit()
            initial = await users.get_role_detail(role.id, db, admin)
            assert [x.id for x in initial.permissions] == [p.id]
            edit = RoleUpdateIn(name=role.name, description="edited", permission_ids=[p.id], revision=initial.revision)
            updated = await users.update_role(role.id, edit, db, admin)
            assert [x.id for x in updated.permissions] == [p.id]
            assert updated.revision != initial.revision

        async def change(actor, ids):
            async with session() as writer:
                payload = RoleUpdateIn(name=role.name, permission_ids=ids, revision=updated.revision)
                try:
                    return await users.update_role(role.id, payload, writer, actor)
                except HTTPException as error:
                    assert error.status_code == 409
                    return None

        results = await asyncio.wait_for(asyncio.gather(change(admin,[q.id]), change(second,[p.id,q.id])), 10)
        winner, = [r for r in results if r]
        async with session() as db:
            latest = await users.get_role_detail(role.id, db, admin)
            assert latest.revision == winner.revision
            clear = RoleUpdateIn(name=role.name, permission_ids=[], revision=latest.revision)
            with pytest.raises(HTTPException) as exc:
                await users.update_role(role.id, clear, db, admin)
            assert exc.value.status_code == 400
            clear.confirm_clear = True
            assert not (await users.update_role(role.id, clear, db, admin)).permissions
            read = await employees.list_employee_permissions(first.id, db, manager)
            revoke = DirectPermissionsIn(grants=[], revision=read["revision"])
            with pytest.raises(HTTPException) as exc:
                await employees.replace_employee_permissions(replacement.id, revoke, db, manager)
            assert exc.value.status_code == 409
            saved = await employees.replace_employee_permissions(first.id, revoke, db, manager)
            assert saved["direct"][0]["site_ids"] == [b.id]
            with pytest.raises(HTTPException) as exc:
                await employees.replace_employee_permissions(first.id, revoke, db, manager)
            assert exc.value.status_code == 409
            args = BulkAssignRoleIn(role_id=role.id, site_id=a.id)
            with pytest.raises(HTTPException) as exc:
                await users.preview_bulk_role(args.model_copy(update={"department_id":unit.id}), db, admin)
            assert exc.value.status_code == 400
            preview = await users.preview_bulk_role(args, db, admin)
            assert preview["total"] == 1
            first.is_active, replacement.is_active = False, True
            db.add_all([first, replacement])
            await db.commit()
            apply = BulkApplyIn(**args.model_dump(), revision=preview["revision"])
            with pytest.raises(HTTPException) as exc:
                await users.bulk_assign_role(apply, db, admin)
            assert exc.value.status_code == 409
            assert not await db.scalar(select(UserRole).where(UserRole.role_id==role.id))
            fresh = await users.preview_bulk_role(args, db, admin)
            assert fresh["total"] == 1
            apply.revision = fresh["revision"]
            assert (await users.bulk_assign_role(apply, db, admin)).assigned_count == 1
            assert await db.scalar(select(UserRole.user_id).where(UserRole.role_id==role.id)) == other.id
    finally:
        await engine.dispose()
