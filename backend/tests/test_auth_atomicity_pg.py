"""I14: transaction-level checks only, no login endpoints or live senders."""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core import rate_limit as limits
from app.models.login_security import CaptchaChallenge
from app.models.push_subscription import PushSubscription
from app.models.rate_limit import LoginAttempt
from app.models.user import User
from app.models.user_session import UserSession
from app.models.verification_code import VerificationCode
from app.services import login_security_service as security, otp_service as otp


@pytest_asyncio.fixture
async def sessions():
    url = os.getenv("I14_URL")
    if not url:
        pytest.skip("Requires migrated, disposable PostgreSQL I14_URL")
    target = make_url(url)
    assert target.host == "127.0.0.1" and target.database == "faipco_i14_test" and not target.query
    engine = create_async_engine(url)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def pair(sessions, operation):
    # Both transactions have independent, live PostgreSQL connections before starting.
    gate = asyncio.Barrier(2)
    pids = set()

    async def worker():
        async with sessions() as db:
            pids.add(await db.scalar(select(func.pg_backend_pid())))
            await gate.wait()
            return await operation(db)

    results = await asyncio.wait_for(asyncio.gather(worker(), worker()), 10)
    assert len(pids) == 2
    return results


@pytest.mark.asyncio
async def test_counter_crosses_each_tier_and_resets(sessions):
    key = "test-" + uuid4().hex

    async def fail(db):
        return await limits.record_failed_login(db, key, 3, [60, 300])

    async with sessions() as db:
        assert await fail(db) == 1
        assert await fail(db) == 2
    assert sorted(await pair(sessions, fail)) == [3, 4]
    async with sessions() as db:
        assert await limits.get_fail_count(db, key) == 4
        assert 0 < await limits.check_login_lockout(db, key) <= 60
    assert sorted(await pair(sessions, fail)) == [5, 6]
    async with sessions() as db:
        assert 60 < await limits.check_login_lockout(db, key) <= 300
        await security.unlock_key(db, key)
        assert await limits.get_fail_count(db, key) == 0
        assert await limits.check_login_lockout(db, key) is None
        await limits.record_failed_login(db, key, 1, [30])
        assert await limits.check_login_lockout(db, key) is not None
        await limits.reset_login_attempts(db, key)
    async with sessions() as db:
        assert await limits.check_login_lockout(db, key) is None
        assert await limits.get_fail_count(db, key) == 0


@pytest.mark.asyncio
async def test_counter_aborted_transaction_never_publishes_partial_state(sessions, monkeypatch):
    key = "test-" + uuid4().hex
    async with sessions() as db:
        async def fail_commit():
            await db.flush()
            async with sessions() as other:
                assert await limits.get_fail_count(other, key) == 0
            raise RuntimeError("fixture rollback")

        monkeypatch.setattr(db, "commit", fail_commit)
        with pytest.raises(RuntimeError, match="fixture rollback"):
            await limits.record_failed_login(db, key, 1)
        await db.rollback()
    async with sessions() as db:
        assert await db.scalar(select(LoginAttempt).where(LoginAttempt.identifier == key)) is None


@pytest.mark.asyncio
async def test_captcha_claim_and_expiry(sessions):
    async def new(ttl):
        key = str(uuid4())
        async with sessions() as db:
            db.add(CaptchaChallenge(id=key, answer_hash=security._answer_hash(key, "23456"),
                                    expires_at=datetime.now(timezone.utc)+timedelta(seconds=ttl)))
            await db.commit()
        return key

    key = await new(60)
    accepted = await pair(sessions, lambda db: security.verify_captcha(db, key, "۲۳۴۵۶"))
    assert sorted(accepted) == [False, True]
    for ttl, answer in [(60, "wrong"), (-10, "23456")]:
        key = await new(ttl)
        async with sessions() as db:
            assert not await security.verify_captcha(db, key, answer)
        async with sessions() as db:
            assert not await security.verify_captcha(db, key, "23456")
            assert await db.get(CaptchaChallenge, key) is None


@pytest_asyncio.fixture
async def profile(sessions):
    key = uuid4().hex
    async with sessions() as db:
        user = User(username="fixture-"+key, password_hash="disabled")
        db.add(user)
        await db.flush()
        session = UserSession(user_id=user.id, sid=key)
        db.add(session)
        await db.flush()
        subscription = PushSubscription(user_id=user.id, session_id=session.id, client_ready=True,
            endpoint="https://example.invalid/"+key, p256dh="fixture", auth="fixture")
        db.add(subscription)
        await db.commit()
        uid, sid, sub_id = user.id, session.id, subscription.id
    try:
        yield SimpleNamespace(id=uid, sid=key, username="fixture-"+key)
    finally:
        async with sessions() as db:
            active = await db.get(UserSession, sid)
            linked = await db.get(PushSubscription, sub_id)
            assert active and active.sid == key and active.revoked_at is None
            assert linked and linked.session_id == sid and linked.client_ready
            await db.execute(delete(User).where(User.id == uid, User.username == "fixture-"+key))
            await db.commit()


@pytest.mark.asyncio
async def test_first_issuance_and_consumption_are_single_use(sessions, profile, monkeypatch):
    sent = []
    destination = "synthetic"
    async def send(db, channel, to, code, purpose):
        assert not db.in_transaction()
        sent.append(code)
    monkeypatch.setattr(otp, "_send", send)

    async def issue(db):
        try:
            await otp.request_code(db, profile, purpose="mobile", channel="sms", destination=destination)
            return True
        except otp.OtpError as err:
            assert 0 < err.retry_after <= otp.RESEND_COOLDOWN_SECONDS
            return False

    assert sorted(await pair(sessions, issue)) == [False, True]
    assert len(sent) == 1
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(VerificationCode).where(
            VerificationCode.user_id == profile.id, VerificationCode.used_at.is_(None))) == 1

    async def consume(db):
        try:
            await otp.verify_and_consume(db, profile, purpose="mobile", code=sent[0], destination=destination)
            await db.commit()
            return True
        except otp.OtpError:
            return False
    assert sorted(await pair(sessions, consume)) == [False, True]


@pytest.mark.asyncio
async def test_timeout_removes_only_failed_issuance_and_allows_retry(sessions, profile, monkeypatch):
    sent = []
    async def gateway(db, **kwargs):
        if not sent:
            sent.append("timeout")
            raise TimeoutError("synthetic")
        sent.append(kwargs["code"])
    monkeypatch.setattr(otp, "send_sms_code", gateway)
    async with sessions() as db:
        with pytest.raises(otp.OtpError):
            await otp.request_code(db, profile, purpose="password", channel="sms", destination="test")
    async with sessions() as db:
        assert await db.scalar(select(VerificationCode).where(VerificationCode.user_id == profile.id)) is None
        await otp.request_code(db, profile, purpose="password", channel="sms", destination="test")
        await otp.request_code(db, profile, purpose="mobile", channel="sms", destination="other")
        assert len(sent) == 3
        await otp.verify_and_consume(db, profile, purpose="password", code=sent[1])
        await db.rollback()
    async with sessions() as db:
        await otp.verify_and_consume(db, profile, purpose="password", code=sent[1])
        await db.commit()


@pytest.mark.asyncio
async def test_login_lock_does_not_revoke_existing_session_or_push(sessions, profile):
    from app.services.session_service import validate

    async with sessions() as db:
        await limits.record_failed_login(db, profile.username, 1, [60])
    async with sessions() as db:
        assert await limits.check_login_lockout(db, profile.username) is not None
        assert await validate(db, profile.id, profile.sid) is not None
        await security.unlock_key(db, profile.username)
        assert await validate(db, profile.id, profile.sid) is not None
    # The profile fixture checks the session and push binding after this test.


@pytest.mark.asyncio
async def test_delayed_provider_does_not_hold_lock_or_allow_duplicate(sessions, profile, monkeypatch):
    started, finish = asyncio.Event(), asyncio.Event()
    calls = []

    async def delayed(db, channel, destination, code, purpose):
        calls.append(channel)
        started.set()
        await finish.wait()

    async def issue(channel):
        async with sessions() as db:
            return await otp.request_code(db, profile, purpose="password", channel=channel, destination="test")

    monkeypatch.setattr(otp, "_send", delayed)
    first = asyncio.create_task(issue("sms"))
    try:
        await asyncio.wait_for(started.wait(), 5)
        with pytest.raises(otp.OtpError) as err:
            await asyncio.wait_for(issue("email"), 5)
        assert err.value.retry_after and calls == ["sms"]
    finally:
        finish.set()
        await asyncio.wait_for(first, 5)
