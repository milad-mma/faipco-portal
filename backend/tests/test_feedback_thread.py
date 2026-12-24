"""تست منطق خالص گفتگوی انتقادات و پیشنهادات: محدوده‌ی پاسخ، آشکار شدن هویت و نشانگر «پاسخ جدید»."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest


def _svc():
    pytest.importorskip("sqlalchemy")
    from app.services.feedback_service import FeedbackService

    return FeedbackService


def test_can_reply_scope():
    svc = _svc()
    assert svc._can_reply_to(None, None)  # مجوز سراسری: همه، حتی فرستنده‌ی بدون پرسنل
    assert svc._can_reply_to({1, 2}, 2)
    assert not svc._can_reply_to({1, 2}, 3)
    assert not svc._can_reply_to({1}, None)  # مجوز سایتی ولی فرستنده سایت ندارد
    assert not svc._can_reply_to(set(), 1)


def test_reveal_sender_rules():
    svc = _svc()
    anon = SimpleNamespace(is_anonymous_requested=True, contains_profanity=False)
    flagged = SimpleNamespace(is_anonymous_requested=True, contains_profanity=True)
    public = SimpleNamespace(is_anonymous_requested=False, contains_profanity=False)
    reviewer = SimpleNamespace(is_superuser=False)
    admin = SimpleNamespace(is_superuser=True)
    assert not svc._reveal_sender(anon, reviewer, True)
    assert svc._reveal_sender(anon, admin, True)
    assert svc._reveal_sender(flagged, reviewer, True)
    assert not svc._reveal_sender(flagged, reviewer, False)  # قابلیت خاموش
    assert svc._reveal_sender(public, reviewer, False)


def test_my_item_new_reply_flag():
    svc = _svc()
    from app.models.feedback import FeedbackCategory

    now = datetime.now(timezone.utc)
    fb = SimpleNamespace(
        id=1, category=FeedbackCategory.comment, title="t", message="m", is_anonymous_requested=True,
        status="answered", created_at=now, sender_seen_at=None,
    )
    assert svc._my_item_out(fb, (1, now, False), now).has_new_reply
    fb.sender_seen_at = now + timedelta(seconds=1)
    assert not svc._my_item_out(fb, (1, now, False), now).has_new_reply
    assert not svc._my_item_out(fb, (1, now, True), None).has_new_reply  # فقط پاسخ خود فرستنده
    assert svc._my_item_out(fb, None, None).reply_count == 0


@pytest.mark.asyncio
async def test_notification_link_targets_exact_message_and_reply(monkeypatch):
    from unittest.mock import AsyncMock, Mock
    from app.services import feedback_service as fb

    db = AsyncMock()
    db.execute.return_value = Mock()
    db.execute.return_value.all.return_value = [(14,), (7,)]
    svc = fb.FeedbackService(db)
    sender = SimpleNamespace(id=7, employee_id=None)
    push = AsyncMock()
    monkeypatch.setattr(fb, "enqueue_event_push", push)
    monkeypatch.setattr(fb.notification_templates, "render", AsyncMock(return_value="test"))
    await svc._notify_reviewers_of_new_feedback(sender, 25, 25)
    await svc._notify_reviewers_of_new_feedback(sender, 25, 51, follow_up=True)
    await svc._notify_sender_of_reply(SimpleNamespace(id=25, sender_id=7), 52)
    assert [c.args[1:3] for c in push.await_args_list] == [
        ({14}, "/feedback-report?id=25"),
        ({14}, "/feedback-report?id=25&reply=51"),
        ({7}, "/feedback?tab=mine&id=25&reply=52"),
    ]
    assert len({c.kwargs["event_key"] for c in push.await_args_list}) == 3


@pytest.mark.asyncio
async def test_feedback_queues_visibility_and_paging(monkeypatch):
    pytest.importorskip("aiosqlite")
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.db.session import Base
    from app.models.feedback import FeedbackMessage as M, FeedbackReply as R, FeedbackCategory
    from app.models.site import Site
    from app.models.employee import Employee
    from app.models.user import User
    from app.models.system_setting import SystemSetting
    from app.schemas.feedback import FeedbackListOut

    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        tables = [x.__table__ for x in (Site, Employee, User, M, R, SystemSetting)]
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables))
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        admin, author = [User(id=i, username=str(i), password_hash="dummy", is_superuser=i == 1)
                         for i in [1, 2]]
        db.add_all([admin, author])
        for i in range(1, 16):
            db.add(M(id=i, title="نظر", message="كتاب 10%" if i == 2 else "متن",
                     sender_id=2, category=FeedbackCategory.comment, is_anonymous_requested=True,
                     status={1:"answered", 13:"closed", 14:"in_review", 15:"answered"}.get(i, "new")))
        db.add(R(feedback_id=1, author_user_id=2, is_from_sender=True, body="پیگیری"))
        await db.commit()
        svc = _svc()(db)
        result = FeedbackListOut.model_validate(await svc.get_feedback_list(
            admin, options=True, queue="waiting", page_size=10))
        assert result.options["senders"] == {}
        assert result.counts == dict(waiting=12, closed=1, in_review=1, answered=1)
        assert result.total == 12 and len(result.items) == 10
        assert (await svc.get_feedback_list(admin, personal=True))["total"] == 0
        assert (await svc.get_feedback_list(author, personal=True, q="کتاب 10%"))["total"] == 1
        assert len((await svc.get_feedback_list(author, personal=True, page=2, page_size=10))["items"]) == 5
        from unittest.mock import AsyncMock
        reviewer = User(id=3, username="review", password_hash="dummy", is_superuser=False)
        monkeypatch.setattr(svc, "_get_accessible_scope", AsyncMock(return_value=(None, True)))
        monkeypatch.setattr(svc, "_reply_scope", AsyncMock(return_value=None))
        masked = await svc.get_feedback_list(reviewer, options=True)
        assert masked["options"]["senders"] == {}
        assert all(m.sender_id is None and m.sender_name is None for m in masked["items"])
        assert (await svc.get_feedback_list(reviewer, sender_id=2))["total"] == 0
        monkeypatch.setattr(svc, "_get_accessible_scope", AsyncMock(return_value=({9}, True)))
        assert (await svc.get_feedback_list(reviewer, options=True))["total"] == 0
    await engine.dispose()
