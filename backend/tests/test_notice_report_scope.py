"""I12. Local migrated PostgreSQL only. No external delivery or real attachments."""
import os

import pytest
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.models.employee import Employee, Department
from app.models.notice import Notice, NoticeTarget, NoticeTargetType as Target
from app.models.site import Site
from app.models.user import User, Permission, UserPermission
from app.services.notice_service import NoticeService, NoticePermissionError


@pytest.mark.asyncio
async def test_report_membership_paging_and_actions():
    url = os.getenv("I12_URL")
    if not url:
        pytest.skip("Requires I12_URL on an empty local faipco_i12_test database")
    target = make_url(url)
    assert target.host == "127.0.0.1" and target.database == "faipco_i12_test" and not target.query
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            outer = await conn.begin()
            try:
                async with AsyncSession(bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint") as db:
                    await check_report(db)
            finally:
                await outer.rollback()
    finally:
        await engine.dispose()


async def check_report(db):
    assert await db.scalar(select(Site.id)) is None
    a, b = [Site(name=k, code=k) for k in "AB"]
    db.add_all([a, b])
    await db.flush()
    dep = Department(name="D", code="D", site_id=a.id)
    emp = Employee(first_name="test", last_name="user", personnel_code="12", site_id=b.id)
    admin, author, other = [User(username=k, password_hash="disabled", is_superuser=k=="root")
                            for k in ("root", "sender", "other")]
    db.add_all([emp, dep, admin, author, other])
    await db.flush()
    perm = await db.scalar(select(Permission).where(Permission.code=="notices.site_report"))
    if perm is None:
        perm = Permission(code="notices.site_report")
        db.add(perm)
        await db.flush()
    db.add(UserPermission(user_id=author.id, permission_id=perm.id, site_id=a.id))
    rows = []
    for kind, value in [(Target.all, None), (Target.site, a.id), (Target.department, dep.id),
                        (Target.employee, emp.id), (Target.role, 99999)]:
        row = Notice(sender_id=author.id, title=kind.value, body="synthetic",
                     targets=[NoticeTarget(target_type=kind, target_id=value)])
        db.add(row)
        rows.append(row)
    await db.flush()
    service = NoticeService(db)
    for sites, indices in [([], []), ([a.id], [0,1,2]), ([b.id], [0,3]), ([a.id,b.id], [0,1,2,3])]:
        ids = []
        for offset in range(0, len(indices)+1, 2):
            items, total = await service.get_detailed_notices_for_sites(sites, limit=2, offset=offset)
            assert total == len(indices)
            ids.extend(n.id for n in items)
        assert sorted(ids) == [rows[i].id for i in indices]
    for action in (service.delete_notice, service.resend_push):
        for who, notice, site in [(admin,rows[1],b), (author,rows[0],b), (other,rows[1],a)]:
            with pytest.raises(NoticePermissionError):
                await action(notice.id, who, report_site_id=site.id)
            assert not notice.is_deleted
    await service.delete_notice(rows[1].id, author, report_site_id=a.id)
    assert rows[1].is_deleted
    await service.delete_notice(rows[3].id, author)
    assert rows[3].is_deleted
