"""I13. Only synthetic settings in a migrated, isolated PostgreSQL transaction."""
import os

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.api.v1.endpoints import leave_requests_admin, sites
from app.api.v1.site_settings_revision import HEADER
from app.core.deps import get_current_user
from app.db.session import get_db
from app.models.site import Site, SiteConnection
from app.models.user import User, Permission, UserPermission


@pytest.mark.asyncio
async def test_settings_isolation():
    url = os.getenv("I13_URL")
    if not url:
        pytest.skip("Requires I13_URL on an empty local faipco_i13_test database")
    target = make_url(url)
    assert target.host == "127.0.0.1" and target.database == "faipco_i13_test" and not target.query
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            outer = await conn.begin()
            try:
                async with AsyncSession(bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint") as db:
                    await check_settings(db)
            finally:
                await outer.rollback()
    finally:
        await engine.dispose()


async def check_settings(db):
    assert await db.scalar(select(Site.id)) is None
    a, b = [Site(name=k, code=k) for k in "AB"]
    admin, manager = [User(username=k, password_hash="disabled", is_superuser=k=="root")
                      for k in ("root", "manager")]
    db.add_all([a, b, admin, manager])
    await db.flush()
    perm = await db.scalar(select(Permission).where(Permission.code=="sites.manage"))
    if perm is None:
        perm = Permission(code="sites.manage")
        db.add(perm)
        await db.flush()
    db.add(UserPermission(user_id=manager.id, permission_id=perm.id, site_id=a.id))
    await db.flush()
    app = FastAPI()
    app.include_router(sites.router, prefix="/sites")
    app.include_router(leave_requests_admin.router, prefix="/leave-requests")
    actor = admin
    app.dependency_overrides[get_current_user] = lambda: actor
    app.dependency_overrides[get_db] = lambda: db
    grants = select(UserPermission.user_id, UserPermission.permission_id, UserPermission.site_id)
    before = (await db.execute(grants)).all()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        path = f"/sites/{a.id}"
        other = f"/sites/{b.id}"
        assert (await client.get("/sites/9000000/gps")).status_code == 404
        connection = path + "/connection"
        initial = await client.get(connection)
        assert initial.status_code == 200 and initial.json() is None
        original = {HEADER: initial.headers[HEADER]}
        data = dict(db_type="mssql", host="synthetic", port=1433, username="u",
                    database_name="synthetic", password="fake-fixture-only")
        assert (await client.put(connection, json=data)).status_code == 409
        assert (await client.put(other+"/connection", json=data, headers=original)).status_code == 409
        saved = await client.put(connection, json=data, headers=original)
        assert saved.status_code == 200, saved.text
        assert "password" not in saved.text and data["password"] not in str(saved.headers)
        assert (await client.put(connection, json=data, headers=original)).status_code == 409
        encrypted = select(SiteConnection.password_encrypted).where(SiteConnection.site_id==a.id)
        cipher = await db.scalar(encrypted)
        assert cipher and data["password"] not in cipher
        revision = {HEADER:saved.headers[HEADER]}
        data.update(password="", host="new-host")
        edited = await client.put(connection, json=data, headers=revision)
        assert edited.status_code == 200 and await db.scalar(encrypted) == cipher
        assert (await client.delete(connection, headers=revision)).status_code == 409
        assert (await client.get(connection)).json()["host"] == "new-host"
        actor = manager
        assert (await client.get(other+"/connection")).status_code == 403
        assert (await client.get(other+"/gps")).status_code == 403
        assert (await client.put(other+"/connection", json=data, headers=original)).status_code == 403
        for url, payload in [
            (path+"/gps", dict(gps_latitude=35, gps_longitude=51, gps_radius_meters=150)),
            (path+"/mapping", dict(table_name="Person", personnel_code_column="Code",
                                   first_name_column="Given", last_name_column="Family")),
            (path+"/attendance-mapping", dict(table_name="SyntheticTime", personnel_code_column="Code",
                                              date_column="Day", time_column="Clock")),
            (f"/leave-requests/sites/{a.id}/mapping", dict(card_lookup_table_name="WF_Cards", branch_code_value=7)),
        ]:
            first = await client.get(url)
            assert first.status_code == 200, first.text
            headers = {HEADER:first.headers[HEADER]}
            result = await client.put(url, json=payload, headers=headers)
            assert result.status_code == 200, result.text
            assert (await client.put(url, json=payload, headers=headers)).status_code == 409
            assert result.headers[HEADER] == (await client.get(url)).headers[HEADER]
            if url.startswith("/leave-requests"):
                changed = await client.put(url, json={"table_name":"WF_Test"}, headers={HEADER:result.headers[HEADER]})
                assert changed.json()["card_lookup_table_name"] == "WF_Cards"
                assert changed.json()["branch_code_value"] == 7
        assert (await db.execute(grants)).all() == before
        assert await db.scalar(encrypted) == cipher
        actor = admin
        assert (await client.get(other+"/connection")).json() is None
        assert (await client.get(other+"/gps")).json()["gps_latitude"] is None
        # An empty synthetic section after delete gets its own scoped version.
        mapping = path + "/mapping"
        latest = (await client.get(mapping)).headers[HEADER]
        removed = await client.delete(mapping, headers={HEADER: latest})
        assert removed.status_code == 204
        empty = await client.get(mapping)
        assert empty.json() is None and empty.headers[HEADER] == removed.headers[HEADER] != latest
        assert (await client.delete(mapping, headers={HEADER: latest})).status_code == 409
        assert await db.scalar(encrypted) == cipher
