"""Run only on the migrated, disposable PostgreSQL test database."""
import base64
from datetime import datetime, timedelta, timezone
from functools import partial
import hashlib
import os
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.security import decode_token
from app.models.site import Site
from app.models.employee import Employee
from app.models.user import User
from app.models.user_session import UserSession
from app.schemas.mobile import AndroidRecoveryIn, DeviceRegisterIn
from app.services.android_session_recovery import recover as restore

from app.services.mobile_app_service import claim_device_link, register_device


recover = partial(restore, client_ip="127.0.0.1")


def enc(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


@pytest.mark.asyncio
async def test_device_recovery_and_revocations(monkeypatch):
    url = os.getenv("RETENTION_TEST_URL")
    if not url:
        pytest.skip("Requires disposable test PostgreSQL at revision 183")
    target = make_url(url)
    assert target.host in ("127.0.0.1", "localhost") and target.database == "faipco_retention_test"
    assert not target.query
    engine = create_async_engine(url)
    async with engine.connect() as conn:
        outer = await conn.begin()
        factory = async_sessionmaker(conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
        async with factory() as db:
            site = Site(code="recovery", name="Test")
            db.add(site)
            await db.flush()
            employee = Employee(site_id=site.id, personnel_code="fixture", first_name="Test", last_name="Only")
            db.add(employee)
            await db.flush()
            user = User(username="recovery-fixture", employee_id=employee.id, password_hash="disabled")
            db.add(user)
            await db.flush()
            now = datetime.now(timezone.utc)
            session = UserSession(user_id=user.id, sid=str(uuid4()), created_at=now-timedelta(hours=1))
            db.add(session)
            await db.commit()
            key = ec.generate_private_key(ec.SECP256R1())
            public = enc(key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))
            uid = str(uuid4())

            async def register(modern=True):
                attempt = str(uuid4())
                code = enc(hashlib.sha256(f"faipco-link-v1|{attempt}|{public}".encode()).digest())
                assert await claim_device_link(db, user, code, session.sid)
                return await register_device(db, DeviceRegisterIn(code=code, device_uid=uid,
                    recovery_key=public if modern else None, recovery_attempt=attempt if modern else None), None)

            dev, token = await register(False)
            assert not dev.recovery_key
            old_id = dev.id
            dev, token = await register()
            assert dev.recovery_key == public and dev.id == old_id
            def signed(age=0):
                timestamp = int(now.timestamp()*1000) - age*1000
                link = enc(os.urandom(32))
                digest = hashlib.sha256(token.encode()).hexdigest()
                message = f"faipco-recover-v1|{dev.id}|{uid}|{link}|{timestamp}|{digest}"
                signature = enc(key.sign(message.encode(), ec.ECDSA(hashes.SHA256())))
                return AndroidRecoveryIn(installation=uid, link=link, proof=f"{dev.id}.{timestamp}.{signature}")

            request = signed()
            assert not await recover(db, signed(180))
            assert not await recover(db, request.model_copy(update={"installation":str(uuid4())}))
            assert not await recover(db, request.model_copy(update={"link":enc(os.urandom(32))}))
            for obj, attr, value in [(user,"is_active",False), (user,"password_changed_at",now),
                    (user,"is_superuser",True), (employee,"is_enabled",False), (employee,"is_active",False),
                    (dev,"revoked_at",now), (session,"revoked_at",now),
                    (session,"last_seen_at",now-timedelta(days=3650))]:
                prev = getattr(obj,attr)
                setattr(obj,attr,value)
                await db.flush()
                assert await recover(db, request) is None, attr
                setattr(obj,attr,prev)
                await db.flush()
            from unittest.mock import AsyncMock
            with monkeypatch.context() as patch:
                patch.setattr("app.services.android_session_recovery.is_ip_allowlist_enforced", AsyncMock(return_value=True))
                patch.setattr("app.services.android_session_recovery.is_ip_allowed", AsyncMock(return_value=False))
                assert not await recover(db, request)
            result = await recover(db, request)
            for raw in result:
                claims = decode_token(raw)
                assert claims["sid"] == session.sid and claims["sub"] == str(user.id)
            assert not await recover(db, request)
            dev, token = await register()
            assert not await recover(db, request)
            assert await recover(db, signed())
            assert await db.scalar(select(func.count(UserSession.id)).where(UserSession.user_id == user.id)) == 1
        await outer.rollback()
    await engine.dispose()
