import os
from types import SimpleNamespace
from unittest.mock import AsyncMock
from app.models.employee import Employee
from app.services import employee_contact_service as contacts, otp_service as otp
from app.api.v1.endpoints import auth

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.deps import get_current_user
from app.db.session import get_db
from app.models.site import Site
from app.models.user import User


@pytest.mark.parametrize("scenario", ["add", "edit", "no_phone", "sms_off", "mobile"])
@pytest.mark.asyncio
async def test_contact_sms(monkeypatch, scenario):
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
                    await check_contact(db, monkeypatch, scenario)
            finally:
                await outer.rollback()
    finally:
        await engine.dispose()


async def check_contact(db, monkeypatch, scenario):
    site = Site(name="Synthetic", code="ZZ")
    db.add(site)
    await db.flush()
    old = "09120000000"
    new = "09123334444"
    mail = "new@example.com"
    emp = Employee(site_id=site.id, first_name="A", last_name="B", personnel_code="123",
                   mobile=None if scenario == "no_phone" else old,
                   email=None if scenario == "add" else "old@example.com")
    db.add(emp)
    await db.flush()
    actor = User(username="synthetic", password_hash="disabled", employee_id=emp.id)
    db.add(actor)
    await db.commit()
    send, write = AsyncMock(), AsyncMock()
    monkeypatch.setattr(otp, "_send", send)
    monkeypatch.setattr(otp, "sms_available", AsyncMock(return_value=scenario != "sms_off"))
    mapping = SimpleNamespace(personnel_code_column="Code", mobile_column="Mobile", email_column="Email")
    monkeypatch.setattr(contacts, "_get_mapping_and_connection", AsyncMock(return_value=(mapping, object())))
    monkeypatch.setattr(contacts, "_write_back_to_source", write)
    app = FastAPI()
    app.include_router(auth.router)
    app.dependency_overrides[get_current_user] = lambda: actor
    app.dependency_overrides[get_db] = lambda: db
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        save = "/me/contact-info"
        issue = "/me/email/otp"
        if scenario == "mobile":
            assert (await client.post("/me/mobile/otp", json={"mobile":"۰۹۱۲۳۳۳۴۴۴۴"})).status_code == 200
            assert send.await_args.args[1:3] == ("sms", new)
            assert (await client.put(save, json={"mobile":new,"mobile_otp_code":send.await_args.args[3]})).status_code == 200
            assert emp.email == "old@example.com" and emp.mobile == new
            assert write.await_args.args[-2:] == ("Mobile",new)
            return
        assert (await client.put(save, json={"email":mail,"current_password":"abc"})).status_code == 400
        assert (await client.post(issue, json={"email":"bad"})).status_code == 422
        result = await client.post(issue, json={"email":mail, "mobile":new})
        if scenario in ("sms_off","no_phone"):
            assert result.status_code == 400
            send.assert_not_awaited()
            write.assert_not_awaited()
            return
        assert result.status_code == 200 and old not in result.text
        assert send.await_args.args[1:3] == ("sms",old)
        code = send.await_args.args[3]
        assert (await client.post(issue, json={"email":mail})).status_code == 429
        send.assert_awaited_once()
        data = {"email":mail,"email_otp_code":code}
        for change in ({"email":"other@example.com"},{"mobile":new}):
            assert (await client.put(save,json={**data,**change})).status_code == 400
        emp.mobile = new
        await db.flush()
        assert (await client.put(save,json=data)).status_code == 400
        write.assert_not_awaited()
        emp.mobile = old
        await db.flush()
        assert (await client.put(save,json=data)).status_code == 200
        assert emp.email == mail and emp.mobile == old
        assert write.await_args.args[-2:] == ("Email",mail)
        assert (await client.put(save,json={**data,"email":"other@example.com"})).status_code == 400
        write.assert_awaited_once()
