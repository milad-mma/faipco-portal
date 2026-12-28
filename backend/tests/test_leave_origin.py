"""Only synthetic rows. No external SQL connection or sender."""

import asyncio
import os
from datetime import datetime
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.employee import Employee
from app.models.site import Site
from app.services import leave_guard as g, leave_cancellation as lc
from app.services import kara_attendance_writeback as w
from app.services.kara_request_conflicts import RequestConflictError


def punch(**changes):
    return dict(
        dict(
            Id=99,
            Emp_No=901,
            Date=14050101,
            Time=900,
            Status=0,
            Duration=0,
            DeviceNumber=7,
            Modify=False,
            ApplicationId=32,
            BranchCode=1,
            Checksum=7,
        ),
        **changes
    )


@pytest.mark.parametrize(
    "changes",
    [
        dict(Modify=True),
        dict(DeviceNumber=None),
        dict(DeviceNumber=0),
        dict(ApplicationId=1),
        dict(ApplicationId=65568),
        dict(BranchCode=2),
        dict(Duration=1),
        dict(Status=57),
    ],
)
def test_raw_device_only(changes):
    def ok(row, trail=()):
        return g.device(row, trail, 901, 14050101, 900, 1)

    assert ok(punch()) and not ok(punch(**changes)) and not ok(punch(), ["edited"])


@pytest.mark.parametrize("kind", ["daily", "hourly", "forgotten"])
def test_changed_effect_never_touched(monkeypatch, kind):
    monkeypatch.setattr(g, "snapshot", lambda *a: (punch(), ["extra"], "changed"))
    with pytest.raises(RequestConflictError):
        g.reverse(None, None, dict(EmpNo=901, AcceptCode=0), 903, 1, dict(kind=kind, key=99, stamp="old"))


def test_waiting_never_reverses_an_effect():
    g.reverse(None, None, dict(AcceptCode=8), 903, 1, dict(kind="waiting"))
    with pytest.raises(RequestConflictError):
        g.reverse(None, None, dict(AcceptCode=0), 903, 1, dict(kind="waiting"))


def test_hourly_exact_restore(monkeypatch):
    prior = punch()
    changed = punch(Checksum=0, Status=57, Duration=100, ApplicationId=65568)
    snapshots = iter([(changed, ["1"], "proof"), (prior, ["1", "2"], "verified")])
    monkeypatch.setattr(g, "snapshot", lambda *a: next(snapshots))
    monkeypatch.setattr(w, "_log_user", lambda *a: ("test", "test"))
    monkeypatch.setattr(w, "_jalali_int", lambda *a: prior["Date"])
    calls = []
    monkeypatch.setattr(w, "_update_punch", lambda *a, **kw: calls.append((a, kw)))
    monkeypatch.setattr(w, "_set_io_time", lambda *a: calls.append(a))
    g.reverse(
        None,
        None,
        dict(RequestId=77, EmpNo=901, StartDate=datetime(2026, 3, 21), AcceptCode=0),
        903,
        1,
        dict(kind="hourly", key=99, stamp="proof", checksum=7, offset=0, original=g.digest(prior)),
    )
    assert calls[0][0][2]["Id"] == 99 and calls[0][1] == dict(restore=True, checksum=7)
    assert calls[1][-3:] == (77, None, None)


@pytest.mark.parametrize("kind", ["daily", "forgotten"])
def test_only_inserted_key_deleted(monkeypatch, kind):
    row = dict(
        punch(),
        S_Date=1,
        S_DateStandard=None,
        E_Date=1,
        E_DateStandard=None,
        Requested=1,
        StandardRequested=1,
        Issue_Date=1,
        Type=57,
        Babat="",
        Inc_Type=None,
    )
    monkeypatch.setattr(g, "snapshot", lambda *a: (row, ["log"], "proof"))
    monkeypatch.setattr(w, "_log_user", lambda *a: ("test", "test"))
    log = []
    monkeypatch.setattr(w, "_log_mor_mam", lambda *a: log.append(a))
    monkeypatch.setattr(w, "_log_punch_change", lambda *a, **kw: log.append(a))
    names = NS(t=lambda k: k, c=lambda k, r: r, df_table="punch")
    calls = []
    cursor = NS(execute=lambda sql, args: calls.append((sql, args)), fetchall=lambda: [{"Removed": 99}])
    g.reverse(cursor, names, dict(EmpNo=901, AcceptCode=0), 903, 1, dict(kind=kind, key=99, stamp="proof"))
    assert calls[0][1] == {"k": 99} and "OUTPUT DELETED" in calls[0][0] and len(log) == 1


@pytest.mark.asyncio
async def test_pg_duplicate_decisions_roles_and_rejection(monkeypatch):
    url = os.getenv("I18_URL")
    if not url:
        pytest.skip("Set I18_URL to an isolated local migrated database")
    target = make_url(url)
    assert target.host == "127.0.0.1" and target.database == "faipco_i18_test" and not target.query
    engine = create_async_engine(url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    m = NS(table_name="test", request_id_column="id", branch_code_value=1, application_id_value=1, kara_schema={})
    c = NS(host=uuid4().hex, port=1, database_name="test", db_type=lc.s.DbType.mssql)
    try:
        async with sessions() as db:
            site = Site(code=uuid4().hex, name="Fixture")
            db.add(site)
            await db.flush()
            people = [
                Employee(site_id=site.id, personnel_code=str(k), first_name="Test", last_name="Fixture")
                for k in (901, 902, 903, 904)
            ]
            db.add_all(people)
            await db.flush()
            rec = lc.Receipt(
                site_id=site.id,
                request_id=77,
                employee_id=people[0].id,
                source=lc.source(c, m),
                stamp=lc.stamp(dict(RequestId=77, EmpNo=901, AcceptCode=0, IsFinalApproved=True)),
                effect={"kind": "daily"},
                history=[],
            )
            db.add(rec)
            await db.commit()

        async def resolve(db, site_id, code):
            return await db.get(Employee, people[code - 901].id)

        monkeypatch.setattr(lc.s, "unique_source_employee", resolve)
        monkeypatch.setattr(lc.s.notification_templates, "render", AsyncMock(return_value="Test"))
        writes = []

        def external(c, n, fn, *args):
            if fn == lc.check:
                return {"EmpNo": 901,"StartDate":w.kara_now()}
            assert fn == lc.finalize
            writes.append(args)
            return "cancelled",None

        monkeypatch.setattr(lc.s, "_run_kara_writeback_sync", external)

        async def run(index, stage=None, seq=None, approve=True):
            async with sessions() as db:
                svc = NS(
                    db=db,
                    _get_mapping_and_connection=AsyncMock(return_value=(m, c)),
                    _resolve_approver_emp_no=AsyncMock(return_value=902),
                    _get_hr_officer_emp_no=AsyncMock(return_value=903),
                    _get_kara_names=AsyncMock(return_value=object()),
                )
                decision = NS(stage=stage, sequence=seq, approved=approve, site_id=site.id) if stage else None
                return await lc.process(svc, people[index], 77, "fixture", decision=decision)

        async def race(*args):
            results = await asyncio.gather(run(*args), run(*args), return_exceptions=True)
            assert sum(isinstance(x, dict) for x in results) == 1, results
            assert sum(isinstance(x, RequestConflictError) for x in results) == 1, results

        await race(0)
        async with sessions() as db:
            row = dict(RequestId=77, EmpNo=901, AcceptCode=0, IsFinalApproved=True)
            monkeypatch.setattr(lc.s, "_select_requests_sync", lambda *a: [row])
            svc = NS(
                db=db,
                _same_source_site_ids=AsyncMock(return_value=[site.id]),
                _get_mapping_and_connection=AsyncMock(return_value=(m, c)),
                _resolve_approver_emp_no=AsyncMock(return_value=902),
            )
            pending = await lc.inbox(svc, people[1])
            assert len(pending) == 1
            item = lc.s._normalize_row(pending[0])
            lc.decorate(pending[0], item)
            assert item["cancellation_stage"] == "supervisor" and item["status"] == "pending"
            assert await lc.count_rows(svc, people[1], [{"Rid": 77}]) == ([], 1)
            assert await lc.inbox(svc, people[2]) == []
            svc._same_source_site_ids = AsyncMock(return_value=[-1])
            assert await lc.inbox(svc, people[1]) == []
            svc._same_source_site_ids = AsyncMock(return_value=[site.id])
            svc._resolve_approver_emp_no = AsyncMock(return_value=904)
            assert await lc.inbox(svc, people[1]) == []
            assert await lc.reroute(svc, site.id, m, c, {902}, None, False, "test", None) == 1
            await db.rollback()
        for index in (0, 2, 3):
            with pytest.raises(RequestConflictError):
                await run(index, "supervisor", 1)
        await run(1, "supervisor", 1, False)
        async with sessions() as db:
            svc.db = db
            assert len(await lc.inbox(svc, people[1], history=True)) == 1
            assert len(await lc.inbox(svc, people[2], history=True)) == 0
        await run(0)
        with pytest.raises(RequestConflictError):
            await run(1, "supervisor", 1)
        await race(1, "supervisor", 3)
        assert not writes
        await race(2, "hr", 4)
        assert len(writes) == 1
        async with sessions() as db:
            result = await db.get(lc.Receipt, (site.id, 77))
            assert [e["stage"] for e in result.history] == [
                "supervisor",
                "rejected",
                "supervisor",
                "hr",
                "approved",
            ]
            assert result.reviewer_id is None and result.effect["kind"] == "cancelled"
    finally:
        await engine.dispose()


@pytest.mark.parametrize("failure", ["none", "state", "changed", "existing", "late"])
def test_cancellation_transaction_with_synthetic_sql(monkeypatch, failure):
    """SQLite adapts placeholders and OUTPUT only. No claim about SQL Server lock semantics."""
    import re
    import sqlite3
    from app.services.kara_schema import KaraNames, LEAVE_SCHEMA_DEFAULTS

    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE WF_Requests(RequestId INT PRIMARY KEY, Emp_No INT, IsFinalApproved INT, AcceptCode INT);
        INSERT INTO WF_Requests VALUES (77,901,1,0);
        CREATE TABLE WF_RequestState(RequestId INT, StateId INT, ChangeEmp_No INT, ChangeDate TEXT);
        CREATE TABLE Mor_Mam(RefNumber INT PRIMARY KEY, Emp_No INT, S_Date INT, S_DateStandard TEXT,
        E_Date INT, E_DateStandard TEXT, Requested INT, StandardRequested INT, Issue_Date INT,
        Type INT, Babat TEXT, Inc_Type INT, BranchCode INT);
        INSERT INTO Mor_Mam VALUES(11,901,1,NULL,1,NULL,1,1,1,57,'same',NULL,1);
        INSERT INTO Mor_Mam SELECT 12,Emp_No,S_Date,S_DateStandard,E_Date,E_DateStandard,Requested,
        StandardRequested,Issue_Date,Type,Babat,Inc_Type,BranchCode FROM Mor_Mam WHERE RefNumber=11;
        CREATE TABLE LogMorMam(RefNumber INT,ChangeType INT);
        INSERT INTO LogMorMam VALUES(11,1);
    """)

    class Cursor:
        def execute(self, sql, params):
            sql = sql.replace(" WITH (UPDLOCK,HOLDLOCK)", "")
            sql = re.sub(r"%\((\w+)\)s", r":\1", sql)
            if "OUTPUT DELETED" in sql:
                sql = sql.replace("OUTPUT DELETED.[RefNumber] AS Removed ", "") + " RETURNING RefNumber AS Removed"
            if failure == "state" and params.get("k") == 22:
                raise RequestConflictError("state write failed")
            if failure == "late" and sql.startswith("UPDATE"):
                raise RequestConflictError("status write failed")
            self.rows = [dict(r) for r in db.execute(sql, params)]

        def fetchall(self):
            return self.rows

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    cur = Cursor()
    m = NS(
        table_name="WF_Requests",
        request_id_column="RequestId",
        application_id_value=1,
        kara_schema=dict(LEAVE_SCHEMA_DEFAULTS),
    )
    names = KaraNames(m)
    conn = NS(cursor=lambda **kw: cur, commit=db.commit, rollback=db.rollback, close=lambda: None)
    monkeypatch.setattr(lc.s, "_connect", lambda c: conn)

    def read(*a):
        return dict(
            db.execute(
                "SELECT Emp_No AS EmpNo, RequestId, IsFinalApproved, AcceptCode, CASE WHEN AcceptCode=22 THEN 0 ELSE 1 END AS _Legacy FROM WF_Requests"
            ).fetchone()
        )

    monkeypatch.setattr(lc, "read", read)
    monkeypatch.setattr(w, "_log_user", lambda *a: ("test", "test"))
    monkeypatch.setattr(
        w, "_log_mor_mam", lambda *a: db.execute("INSERT INTO LogMorMam VALUES(?,?)", (a[3], a[4]))
    )
    row = read()
    g.record(cur, names, row, "daily", 11)
    receipt = NS(request_id=77, stamp=lc.stamp(row), effect=dict(row["_effect"], wf=lc.wf_stamp(cur, names, 77)))
    if failure == "existing":
        db.execute("INSERT INTO WF_RequestState VALUES (77,21,901,NULL)")
    if failure == "changed":
        db.execute("UPDATE Mor_Mam SET Babat='changed' WHERE RefNumber=11")
    db.commit()
    before = list(db.iterdump())

    def cancel():
        lc.s._run_kara_writeback_sync(conn, names, lc.finalize, conn, receipt, 901, 903, "2026-03-21T09:00:00")

    if failure == "none":
        cancel()
        assert read()["AcceptCode"] == 22 and read()["IsFinalApproved"] == 1
        assert [x[0] for x in db.execute("SELECT StateId FROM WF_RequestState")] == [21, 22]
        assert [x[0] for x in db.execute("SELECT RefNumber FROM Mor_Mam")] == [12]
        assert [x[0] for x in db.execute("SELECT ChangeType FROM LogMorMam")] == [1, 3]
        before = list(db.iterdump())
    with pytest.raises(RequestConflictError):
        cancel()
    assert list(db.iterdump()) == before
    db.close()
