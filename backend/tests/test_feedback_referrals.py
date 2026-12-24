"""Integration with real SQLAlchemy scopes and synthetic accounts only."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from fastapi import HTTPException


@pytest.mark.asyncio
async def test_private_referral_lifecycle(monkeypatch):
    pytest.importorskip("aiosqlite")
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.db.session import Base
    from app.models.feedback import (
        FeedbackMessage as M,
        FeedbackReply as R,
        FeedbackCategory,
        ProhibitedPhrase,
    )
    from app.models.site import Site
    from app.models.employee import Employee, Department
    from app.models.user import User, Role, UserRole, Permission, UserPermission, RolePermission
    from app.models.system_setting import SystemSetting
    from app.services import feedback_referrals as ref, feedback_service as feedback
    from app.services.push_audience import restrict_business_audience
    from app.schemas.feedback import ReferralIn

    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        tables = [
            x.__table__
            for x in (
                Site,
                Employee,
                Department,
                User,
                Role,
                UserRole,
                Permission,
                UserPermission,
                RolePermission,
                M,
                R,
                SystemSetting,
                ProhibitedPhrase,
                ref.EvaluationManager,
                ref.EvaluationDepartmentSupervisor,
                ref.LeaveRequestApprover,
            )
        ]
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables))
        for table in ("advance_settings", "loan_site_settings"):
            await conn.exec_driver_sql(
                f"CREATE TABLE {table} (site_id INTEGER,site_manager_employee_id INTEGER, is_enabled BOOLEAN)"
            )
    push = AsyncMock()
    monkeypatch.setattr(ref, "enqueue_event_push", push)
    monkeypatch.setattr(feedback, "enqueue_event_push", push)
    monkeypatch.setattr(ref.notification_templates, "render", AsyncMock(return_value="generic"))
    monkeypatch.setattr(
        ref,
        "_kara_sections",
        AsyncMock(return_value=[{"ManagerEmpNo": 4, "SecNo": 3}, {"ManagerEmpNo": 7, "SecNo": 5}]),
    )
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        db.add_all([Site(id=i, code=str(i), name="site") for i in [1, 2]])
        users = {}
        for i in range(1, 8):
            db.add(
                Employee(
                    id=i,
                    site_id=2 if i == 5 else 1,
                    personnel_code=f"00{i}",
                    first_name=f"person{i}",
                    last_name="test",
                    is_active=i != 6,
                )
            )
            users[i] = User(id=i, username=f"user{i}", password_hash="dummy", employee_id=i)
            db.add(users[i])
        manager, author, one, two, other, inactive, viewer = users.values()
        db.add_all(
            [
                Role(id=1, name="site_manager"),
                UserRole(user_id=1, role_id=1, site_id=1),
                Permission(id=1, code="feedback.reply"),
                RolePermission(role_id=1, permission_id=1),
                UserPermission(user_id=7, permission_id=1, site_id=1),
            ]
        )
        db.add_all(
            [
                Department(site_id=2 if i == 5 else 1, code=str(i), name="d", supervisor_user_id=i)
                for i in (3, 5, 6)
            ]
        )
        for i in (1, 2):
            db.add(
                M(
                    id=i,
                    sender_id=2,
                    title="title",
                    message="test",
                    category=FeedbackCategory.comment,
                    is_anonymous_requested=True,
                    sender_personnel_code="002",
                )
            )
        await db.commit()
        svc = feedback.FeedbackService(db)

        async def change(to, version, actor=manager):
            return await ref.change(
                db, actor, 1, ReferralIn(recipient=to, version=version, note="private" + str(version))
            )

        assert {o["id"] for o in await ref.candidates(db, 1, 1)} == {3, 4}
        assert (await svc.get_thread(manager, 1)).can_refer
        for to in (1, 2, 5, 6, 7):
            with pytest.raises(HTTPException):
                await change(to, 0)
        with pytest.raises(HTTPException):
            await change(3, 0, viewer)
        initial = await change(3, 0)
        assert initial.referrals[0].note == "private0"
        assert initial.message.sender_name is None
        assert (await svc.get_feedback_list(manager, queue="referred"))["total"] == 1
        assert "private0" not in str(await svc.get_my_thread(author, 1))
        assert not (await svc.get_thread(viewer, 1)).referrals
        assert (await ref.page(db, one, 1))["total"] == 1
        with pytest.raises(feedback.FeedbackAccessDenied):
            await svc.get_thread(one, 1)
        with pytest.raises(HTTPException):
            await ref.thread(db, one, 2)
        with pytest.raises(HTTPException):
            await change(4, 1, one)
        job = SimpleNamespace(user_ids=[3], key=push.await_args.kwargs["event_key"])
        assert await restrict_business_audience(db, job) == {3}
        assert push.await_args.args[2] == "/feedback?tab=assigned&id=1"
        with pytest.raises(HTTPException):
            await change(4, 0)
        await change(4, 1)
        assert not await restrict_business_audience(db, job)
        with pytest.raises(HTTPException):
            await ref.thread(db, one, 1, "blocked")
        delegated = await ref.thread(db, two, 1)
        assert delegated.referrals[0].note == "private1"
        assert "private0" not in delegated.model_dump_json()
        assert "person2" not in delegated.model_dump_json()
        assert not delegated.can_refer
        msg = await db.get(M, 1)
        msg.contains_profanity = True
        await svc.set_profanity_reveal_enabled(False)
        assert (await ref.thread(db, two, 1)).message.sender_name is None
        await svc.set_profanity_reveal_enabled(True)
        assert (await ref.thread(db, two, 1)).message.sender_name == "person2 test"
        msg.contains_profanity = False
        await db.flush()
        response = await ref.thread(db, two, 1, "answer")
        assert response.message.status == "answered" and not response.message.can_reply
        assert response.replies[0].author_name == "person4 test"
        assert push.await_args.args[1] == {2}
        assert not await ref.pending(db, two.id)
        with pytest.raises(HTTPException):
            await ref.thread(db, two, 1, "duplicate")
        # A new follow-up reaches the assigned person and the ordinary reviewers.
        # SQLite lacks timezone information for the last reviewer timestamp.
        monkeypatch.setattr(svc, "_last_reviewer_reply_at", AsyncMock(return_value={}))
        await svc.add_my_reply(author, 1, "follow-up")
        assert await ref.pending(db, two.id) == 1
        assert push.await_args_list[-2].args[1] == {4}
        assert 4 not in push.await_args.args[1]
        # Retirement invalidates both the inbox and the queued alert.
        msg = await db.get(M, 1)
        msg.status = "new"
        await db.flush()
        assert await ref.alert(db, msg, 10) == 4
        assert push.await_args.args[2].endswith("&reply=10")
        (await db.get(Employee, 4)).is_active = False
        await db.flush()
        assert not await ref.pending(db, two.id)
        with pytest.raises(HTTPException):
            await ref.thread(db, two, 1)
        await change(3, 2)
        assert not await restrict_business_audience(db, job)
        canceled = await change(None, 3)
        assert len(canceled.referrals) == 4
        assert not await ref.pending(db, one.id)
        with pytest.raises(HTTPException):
            await ref.thread(db, one, 1)
        assert (await svc.add_reviewer_reply(manager, 1, "reply")).message.status == "answered"
    await engine.dispose()
