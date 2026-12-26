"""Only on a disposable migrated, empty PostgreSQL database. Outer rollback."""
import os
import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from app.services.employee_cleanup_service import (
    delete_orphaned_inactive_employees as execute, find_orphaned_inactive_employees as preview, preview_token,
)


@pytest.mark.skipif(not os.getenv("FAIPCO_DISPOSABLE_PG"), reason="requires disposable PostgreSQL")
@pytest.mark.asyncio
async def test_history_scope_stale_and_positive():
    engine = create_async_engine(os.environ["FAIPCO_DISPOSABLE_PG"])
    async with engine.connect() as conn:
        outer = await conn.begin()
        try:
            async with AsyncSession(bind=conn, join_transaction_mode="create_savepoint") as db:
                async def sql(s):
                    return await db.execute(text(s))
                assert (await sql("select count(*) from employees")).scalar() == 0
                await sql("insert into sites(id,name,code) values (901,'A','a'),(902,'B','b')")
                await sql("""insert into employees(id,site_id,personnel_code,first_name,last_name,is_active)
                    select i, case when i=5 then 902 else 901 end, i::text,'N','S',i=4
                    from generate_series(1,6) i""")
                await sql("insert into family_profiles(employee_id) values (1)")
                await sql("""insert into bank_definitions(id,site_id,name,is_required,account_number_mode,
                    sheba_mode,card_number_mode,is_active,sort_order)
                    values(1,901,'bank',true,'required','required','optional',true,1)""")
                await sql("insert into employee_bank_accounts(employee_id,bank_id) values (2,1)")
                await sql("""insert into certificate_settings(site_id,policy)
                    values(901,'{"hr":[6]}')""")
                from app.api.v1.endpoints.employees import _cleanup_scope
                from app.models.user import User, UserPermission, Permission
                user = User(username="synthetic", password_hash="disabled")
                db.add(user)
                await db.flush()
                with pytest.raises(HTTPException) as denied:
                    await _cleanup_scope(db, user, lock=True)
                assert denied.value.status_code == 403
                permission = await db.scalar(select(Permission).where(Permission.code == "users.manage"))
                if not permission:
                    permission = Permission(code="users.manage")
                    db.add(permission)
                    await db.flush()
                db.add(UserPermission(user_id=user.id, permission_id=permission.id, site_id=901))
                await db.flush()
                assert await _cleanup_scope(db, user, lock=True) == {901}
                assert not await preview(db, set())
                assert [e.id for e in await preview(db, None)] == [3,5]
                rows = await preview(db, {901})
                assert [e.id for e in rows] == [3]
                token = preview_token(7, rows)
                with pytest.raises(HTTPException) as err:
                    await execute(db, {901}, actor_id=8, token=token)
                assert err.value.status_code == 409
                await sql("update employees set is_active=false where id=4")
                with pytest.raises(HTTPException):
                    await execute(db, {901}, actor_id=7, token=token)
                await sql("insert into family_profiles(employee_id) values (4)")
                assert await execute(db, {901}, actor_id=7, token=token) == 1
                assert (await sql("select id from employees order by id")).scalars().all() == [1,2,4,5,6]
        finally:
            await outer.rollback()
    await engine.dispose()
