from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

pytest.importorskip("aiosqlite")
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.api.v1.endpoints.notices import my_notices
from app.services.notice_service import (
    NoticeService, Notice, NoticeTarget, NoticeTargetType, NoticeType,
    NoticeStatus, NoticeArchive, NoticeRead, UserRole,
)


@pytest.mark.asyncio
async def test_unread_before_paging_includes_archived_and_excludes_receipts(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        for model in (UserRole, Notice, NoticeTarget, NoticeRead, NoticeArchive):
            await conn.run_sync(model.__table__.create)
    monkeypatch.setattr(NoticeService, "_resolve_sender_details", AsyncMock(return_value={}))
    monkeypatch.setattr(NoticeService, "attachments_meta", AsyncMock(return_value={}))
    async with async_sessionmaker(engine)() as db:
        now = datetime.now(timezone.utc)
        for i in range(1, 16):
            db.add(Notice(id=i, sender_id=1, title=str(i), body="text", created_at=now,
                          status=NoticeStatus.published,
                          notice_type={14: NoticeType.payroll, 15: NoticeType.attendance_card}.get(i, NoticeType.normal),
                          targets=[NoticeTarget(target_type=NoticeTargetType.all)]))
        db.add_all([NoticeRead(notice_id=i, user_id=1) for i in (12, 13)])
        db.add(NoticeArchive(notice_id=11, user_id=1))
        db.add(NoticeRead(notice_id=11, user_id=2))
        await db.commit()
        kw = dict(db=db, current_user=SimpleNamespace(id=1, employee_id=None))
        first = await my_notices(**kw, archived="all", unread_only=True)
        second = await my_notices(**kw, archived="all", unread_only=True, page=2)
        assert first.total == first.unread_total == 11
        assert first.items[0].is_archived
        assert [x.id for x in first.items + second.items] == list(range(11, 0, -1))
        assert not any(x.is_read for x in first.items + second.items)
        assert (await my_notices(**kw)).total == 12
    await engine.dispose()
