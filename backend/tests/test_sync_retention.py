"""Synthetic HR snapshots. No external connector, notifications or real employee data."""
import os
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from app.db.session import Base
from app.models.employee import Employee, Department, EmployeeMapping
from app.models.site import Site, SiteConnection, DbType
from app.models.sync_log import SyncLog
from app.models.user import User
from app.models.user_session import UserSession
from app.sync_engine.sync_service import SyncService, SyncError


class LocalAsync:
    def __init__(self, db):
        self.db = db
        self.add = db.add
        self.get_bind = db.get_bind

    @asynccontextmanager
    async def begin_nested(self):
        with self.db.begin_nested():
            yield

    async def execute(self, stmt):
        return self.db.execute(stmt)

    async def flush(self):
        self.db.flush()

    async def commit(self):
        self.db.commit()

    async def rollback(self):
        self.db.rollback()


def mapping(site_id):
    return EmployeeMapping(site_id=site_id, table_name="fixture", personnel_code_column="id",
                           first_name_column="first", last_name_column="last",
                           branch_code_column="branch", branch_code_value="1",
                           is_active_column="cut", is_active_inverted=True)


def connection(site_id):
    return SiteConnection(site_id=site_id, db_type=DbType.mssql, host="invalid.fixture", port=1,
                          database_name="fixture", username="fake", password_encrypted="unused")


def employee(site_id, code, **kwargs):
    return Employee(site_id=site_id, personnel_code=code, first_name="Original", last_name="Fixture", **kwargs)


def row(code="001", **kw):
    return dict({"id": code, "first": "Updated", "last": "Fixture", "branch": "1", "cut": 0}, **kw)


def service(db, rows):
    svc = SyncService(db)
    fetch = AsyncMock(return_value=rows)
    if isinstance(rows, Exception):
        fetch.side_effect = rows
    svc._build_adapter = lambda _: SimpleNamespace(fetch_rows=fetch)
    svc._insurance_on_status_change = AsyncMock()
    svc._reassign_leave_approvers = AsyncMock()
    return svc


@pytest.mark.asyncio
@pytest.mark.parametrize("rows", [
    [], [row(branch="2")], [row("999")], [row("")], [row(), row(" 001 ", cut=1)],
    [row(cut=None)], [row(cut="unexpected")], [row(cut=2)], [{"id": "001", "branch": "1"}],
    RuntimeError("secret source message"),
])
async def test_bad_snapshot_no_changes(rows):
    with local() as db:
        svc = service(LocalAsync(db), rows)
        log = await svc.run_sync(1)
        db.expire_all()
        assert log.status.value == "failed" and "secret" not in log.error_message
        assert not any([log.deactivated_count, log.updated_count, log.inserted_count])
        assert db.get(Employee, 1).first_name == "Original" and db.get(Employee, 1).is_active
        assert db.get(Employee, 2).is_active
        svc._insurance_on_status_change.assert_not_called()
        svc._reassign_leave_approvers.assert_not_called()


def local():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[m.__table__ for m in
        [Site, Department, Employee, EmployeeMapping, SiteConnection, SyncLog, User, UserSession]])
    db = Session(engine, expire_on_commit=False)
    db.add_all([Site(id=1, name="Fixture", code="F"), connection(1), mapping(1),
                employee(1, "001", id=1), employee(1, "MAN", id=2, is_manually_created=True)])
    db.commit()
    return db


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["missing", "branch", "unassigned", "sibling", "photos",
                                  "no_flag", "normal", "partial_config", "empty_root"])
async def test_scope_and_optional_steps(case):
    with local() as db:
        m = db.scalar(select(EmployeeMapping))
        db.add(employee(1, "002", id=3, is_active=case != "no_flag", is_enabled=False))
        rows = [row()]
        if case in {"branch", "unassigned", "sibling", "normal", "photos", "no_flag"}:
            rows.append(row("002", branch="2" if case == "branch" else "1", cut=1 if case == "branch" else 0))
        svc = service(LocalAsync(db), rows)
        if case in {"unassigned", "sibling", "empty_root"}:
            m.department_column = "unit"
            for i, item in enumerate(rows):
                item["unit"] = "A" if i == 0 else "B"
            svc._resolve_org_scope = AsyncMock(return_value=(
                {"A": None if case == "empty_root" else 1, "B": 2 if case == "sibling" else None}, {2}))
        if case == "no_flag":
            m.is_active_column = None
            m.is_active_inverted = False
        if case == "partial_config":
            m.branch_code_value = ""
        if case == "photos":
            async def fail_photo(*_):
                db.get(Employee, 1).first_name = "Bad"
                db.flush()
                raise ValueError("photo")
            svc._sync_employee_photos = fail_photo
        db.commit()
        log = await svc.run_sync(1)
        db.expire_all()
        failed = case in {"partial_config", "empty_root"}
        expected = "failed" if failed else "success" if case in {"normal", "no_flag"} else "partial"
        assert log.status.value == expected, log.error_message
        assert db.get(Employee, 1).first_name == ("Original" if failed else "Updated")
        assert db.get(Employee, 2).is_active and not db.get(Employee, 3).is_enabled
        assert db.get(Employee, 3).is_active == (case != "no_flag")
        assert log.deactivated_count == 0
        if expected == "partial":
            assert log.warning_message
        svc._reassign_leave_approvers.assert_not_called()


@pytest_asyncio.fixture
async def sessions():
    url = os.getenv("I16_URL")
    if not url:
        pytest.skip("Set I16_URL to a disposable migrated local PostgreSQL database")
    target = make_url(url)
    assert target.host == "127.0.0.1" and target.database == "faipco_i16_test" and not target.query
    engine = create_async_engine(url)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def setup_site(db):
    site = Site(code=uuid4().hex, name="Fixture")
    db.add(site)
    await db.flush()
    emp = employee(site.id, "001")
    db.add_all([connection(site.id), mapping(site.id), emp, employee(site.id, "MAN", is_manually_created=True)])
    await db.flush()
    user = User(username=uuid4().hex, password_hash="unused", employee_id=emp.id)
    db.add(user)
    await db.flush()
    device = UserSession(user_id=user.id, sid=str(uuid4()))
    db.add(device)
    await db.commit()
    return site.id, emp.id, user.id, device.id


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["empty", "wrong", "partial", "late", "sql", "cut", "active_flag", "rejoin"])
async def test_pg_employee_account_and_session(sessions, case):
    async with sessions() as db:
        sid, eid, uid, did = await setup_site(db)
        other, other_emp, other_user, other_device = await setup_site(db)
        rows = [row(cut=1), row("003", cut=1)]
        if case == "empty":
            rows = []
        if case == "wrong":
            rows = [row(branch="2")]
        if case == "partial":
            db.add(employee(sid, "002"))
            await db.commit()
            rows = [row("002")]
        if case == "active_flag":
            m = await db.scalar(select(EmployeeMapping).where(EmployeeMapping.site_id == sid))
            m.is_active_inverted = False
            await db.commit()
            rows = [row(cut="۰")]
        svc = service(db, rows)
        if case in {"late", "sql"}:
            async def fail(*_):
                if case == "sql":
                    await db.execute(text("SELECT 1 / 0"))
                raise RuntimeError("downstream")
            svc._insurance_on_status_change = fail
        log = await svc.run_sync(sid)
        cut = case in {"cut", "active_flag", "rejoin"}
        assert log.status.value == ("success" if cut else "partial" if case == "partial" else "failed"), log.error_message
        assert log.deactivated_count == int(cut)
        assert svc._reassign_leave_approvers.await_count == int(cut)
        if cut:
            assert log.skipped_inactive_count == (0 if case == "active_flag" else 1)
            assert (await svc.run_sync(sid)).deactivated_count == 0
            assert svc._reassign_leave_approvers.await_count == 1
        if case == "rejoin":
            assert (await service(db, [row()]).run_sync(sid)).status.value == "success"
    async with sessions() as check:
        emp = await check.get(Employee, eid)
        user = await check.get(User, uid)
        device = await check.get(UserSession, did)
        assert emp.is_active == user.is_active == (not cut or case == "rejoin")
        assert emp.first_name == ("Updated" if cut else "Original")
        assert (device.revoked_at is not None) == cut
        assert device.revoked_reason == ("deactivated" if cut else None)
        assert (await check.get(Employee, other_emp)).is_active
        assert (await check.get(User, other_user)).is_active
        assert (await check.get(UserSession, other_device)).revoked_at is None
        assert (await check.scalar(select(SiteConnection).where(
            SiteConnection.site_id == sid))).last_sync_status.value == log.status.value


@pytest.mark.asyncio
async def test_pg_shared_source_lock(sessions):
    async with sessions() as first, sessions() as second:
        sid, *_ = await setup_site(first)
        sibling, *_ = await setup_site(second)
        svc = service(first, [row()])
        async def concurrent_fetch(*_):
            for target in [sid, sibling]:
                with pytest.raises(SyncError, match="در حال اجرا"):
                    await service(second, [row()]).run_sync(target)
                await second.rollback()
            return [row()]
        svc._build_adapter = lambda _: SimpleNamespace(fetch_rows=concurrent_fetch)
        assert (await svc.run_sync(sid)).status.value == "success"
        assert (await service(second, [row()]).run_sync(sibling)).status.value == "success"


@pytest.mark.asyncio
async def test_pg_transfer_preserves_identity_and_reports_scope(sessions):
    from app.api.v1.endpoints.sync import _status_summary_for_sites
    from app.models.site_transfer import SiteTransfer
    async with sessions() as db:
        source, eid, uid, did = await setup_site(db)
        dest, existing, *_ = await setup_site(db)
        (await db.get(Employee, existing)).personnel_code = "002"
        db.add(employee(source, "003"))
        for m in (await db.scalars(select(EmployeeMapping).where(EmployeeMapping.site_id.in_([source, dest])))):
            m.department_column = "unit"
        await db.commit()
        for sid, sibling, expected in [(source, dest, "partial"), (dest, source, "success")]:
            svc = service(db, [row(unit="B"), row("002", unit="B"), row("003", unit="A")])
            svc._resolve_org_scope = AsyncMock(return_value=({"A": source, "B": dest}, {sibling}))
            result = await svc.run_sync(sid)
            assert result.status.value == expected, result.error_message
            assert result.deactivated_count == 0 and result.transferred_count == int(sid == dest)
            svc._reassign_leave_approvers.assert_not_called()
        summary = await _status_summary_for_sites(db, {source})
        assert summary["partial_today"] == summary["total_sites"] == 1
        assert summary["success_today"] == summary["failed_today"] == 0
        assert (await svc.get_status_summary())["partial_today"] >= 1
    async with sessions() as check:
        emp = await check.get(Employee, eid)
        assert emp.site_id == dest and emp.is_active
        assert (await check.get(User, uid)).employee_id == eid
        assert (await check.get(UserSession, did)).revoked_at is None
        assert (await check.scalar(select(SiteTransfer).where(SiteTransfer.employee_id == eid))).to_site_id == dest


@pytest.mark.asyncio
async def test_pg_injected_precommit_failure_reverts_employee_and_session(sessions):
    async with sessions() as db:
        sid, eid, uid, did = await setup_site(db)
        svc = service(db, [row(cut=1)])
        real_commit = db.commit

        async def commit():
            db.commit = real_commit
            raise RuntimeError("failure before database commit")

        db.commit = commit
        result = await svc.run_sync(sid)
        assert result.status.value == "failed" and result.deactivated_count == 0
        svc._reassign_leave_approvers.assert_not_called()
    async with sessions() as check:
        assert (await check.get(Employee, eid)).is_active
        assert (await check.get(User, uid)).is_active
        assert (await check.get(UserSession, did)).revoked_at is None
