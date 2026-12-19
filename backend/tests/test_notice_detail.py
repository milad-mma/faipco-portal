from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.v1.endpoints.notices import received_notice
from app.db.session import Base
from app.models.attendance_card_receipt import AttendanceCardReceipt
from app.services.notice_service import (
    NoticeService, Notice, NoticeTarget, NoticeTargetType, NoticeType, NoticeStatus,
    NoticeArchive, NoticeRead, NoticeAttachment, UserRole, User, Department,
    Employee, PayrollReceipt,
)


@pytest_asyncio.fixture
async def detail_db():
    pytest.importorskip("aiosqlite")
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [User, UserRole, Employee, Department, Notice, NoticeTarget, NoticeAttachment,
              NoticeRead, NoticeArchive, PayrollReceipt, AttendanceCardReceipt]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=[m.__table__ for m in tables]))
    queries = []
    event.listen(engine.sync_engine, "before_cursor_execute", lambda c, cur, stmt, *args: queries.append(stmt))
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        now = datetime.now(timezone.utc)
        for i in [1, 2, 3]:
            db.add(Employee(id=i, site_id=i, personnel_code=str(i), first_name="A", last_name="B",
                            created_at=now - timedelta(days=1)))
            db.add(User(id=i, username=f"user{i}", employee_id=i, password_hash="dummy"))
        db.add(Notice(id=7, sender_id=3, title="Test", body="Text", created_at=now,
                      status=NoticeStatus.published, notice_type=NoticeType.normal,
                      targets=[NoticeTarget(target_type=NoticeTargetType.employee, target_id=1)]))
        for i in [1,2]:
            db.add(NoticeAttachment(id=i, notice_id=7, file_name="test.pdf", content_type="application/pdf",
                                    size_bytes=4, data=b"test", file_ref="secret"))
        db.add(NoticeArchive(notice_id=7,user_id=1))
        await db.commit()
        yield db, await db.get(User, 1), queries
    await engine.dispose()


@pytest.mark.asyncio
async def test_personal_notice_query_count_and_read(detail_db):
    db, user, queries = detail_db
    svc = NoticeService(db)
    queries.clear()
    item = await received_notice(7,db,user)
    assert len(queries) == 1
    assert "notice_attachments.data" not in queries[0] and "file_ref" not in queries[0]
    assert not item.is_read and item.is_archived and len(item.attachment_items) == 2
    assert not item.targets and item.sender_name == "A B"
    queries.clear()
    assert await svc.mark_as_read(7,user)
    assert len(queries) == 1
    first = await db.scalar(select(NoticeRead.read_at))
    assert await svc.mark_as_read(7,user)
    assert list(await db.scalars(select(NoticeRead.read_at))) == [first]
    assert (await svc.received_notice(7,user)).is_read


@pytest.mark.asyncio
async def test_private_expired_deleted_future_and_before_hire(detail_db):
    db, user, _ = detail_db
    other = await db.get(User,2)
    svc = NoticeService(db)
    with pytest.raises(HTTPException) as exc:
        await received_notice(7,db,other)
    assert exc.value.status_code == 404
    assert not await svc.mark_as_read(7,other)
    assert await svc.received_notice(999,user) is None
    n = await db.get(Notice,7)
    now = datetime.now(timezone.utc)
    for key, value in [('status', NoticeStatus.draft), ('is_deleted',True),
                       ('expire_at', now-timedelta(days=1)), ('publish_at',now+timedelta(days=1)),
                       ('created_at',now-timedelta(days=2))]:
        original = getattr(n,key)
        setattr(n,key,value)
        await db.flush()
        assert await svc.received_notice(7,user) is None
        assert not await svc.mark_as_read(7,user)
        setattr(n,key,original)
    assert not await db.scalar(select(NoticeRead.id))


@pytest.mark.asyncio
@pytest.mark.parametrize('kind,model,field', [
    (NoticeType.payroll, PayrollReceipt, 'has_my_payroll_receipt'),
    (NoticeType.attendance_card, AttendanceCardReceipt, 'has_my_attendance_card'),
])
async def test_personal_receipt_flag(detail_db,kind,model,field):
    db, user, queries = detail_db
    n = await db.get(Notice,7)
    n.notice_type = kind
    for employee_id in [2,1]:
        db.add(model(notice_id=7,employee_id=employee_id,source_personnel_code=str(employee_id),
                     fields_json="{}", created_at=datetime.now(timezone.utc)))
        await db.flush()
        queries.clear()
        item = await received_notice(7, db, user)
        assert getattr(item, field) == (employee_id == 1)
        assert len(queries) == 1 and "fields_json" not in queries[0]
