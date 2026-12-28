"""Synthetic source rows only. PostgreSQL tests run only on the opt-in local fixture."""

import os
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.models.employee import Employee
from app.models.site import Site
from app.services import leave_external as x, leave_cancellation as lc, leave_guard as g, leave_removal as rm
from app.services.kara_request_conflicts import RequestConflictError
from app.services.kara_schema import KaraNames, LEAVE_SCHEMA_DEFAULTS, ATTENDANCE_SCHEMA_DEFAULTS

cards = {(False, 17): "A", (False, 9): "B"}


def names():
    return KaraNames(
        N(
            kara_schema=LEAVE_SCHEMA_DEFAULTS,
            card_lookup_table_name="WF_Cards",
            card_lookup_id_column="Card_No",
            branch_code_value=1,
            application_id_value=4,
            is_final_approved_column="IsFinalApproved",
            request_id_column="RequestId",
            table_name="WF_Requests",
        ),
        N(
            kara_schema=ATTENDANCE_SCHEMA_DEFAULTS,
            mapping_mode="single_column",
            table_name="DataFile",
            personnel_code_column="Emp_No",
            date_column="Date",
            time_column="Time",
        ),
    )


def raw(**fields):
    return dict(
        dict(
            Id=99,
            Emp_No=901,
            Date=14040101,
            Time=705,
            ApplicationId=32,
            Status=17,
            Duration=0,
            BranchCode=1,
            Modify=0,
            Checksum=123,
            DeviceNumber=4,
            Direction=0,
        ),
        **fields
    )


@pytest.mark.parametrize(
    "changes,trail,device",
    [
        ({}, [], True),
        ({"Status": 9}, [], True),
        ({"Modify": 1}, [], False),
        ({"ApplicationId": 1}, ["a"], False),
        ({"ApplicationId": 65568}, ["a"], False),
        ({"ApplicationId": 262176}, ["a"], False),
        ({"Status": 99}, [], False),
        ({"DeviceNumber": None}, [], False),
        ({}, ["manual"], False),
        ({"Duration": 40}, [], False),
    ],
)
def test_device_provenance(changes, trail, device):
    e = x.describe(names(), raw(**changes), trail, "test", False, 901, cards)
    assert (e["origin"] == "device") == device
    if not device:
        cur = Mock()
        with pytest.raises(RequestConflictError):
            x.change_device(cur, names(), 901, e, cards, 903)
        cur.execute.assert_not_called()


@pytest.mark.parametrize("card,duration", [(None, 0), (9, 45)])
def test_device_only_changes_annotation(monkeypatch, card, duration):
    n = names()
    e = x.describe(n, raw(), [], "test", False, 901, cards)
    cur = Mock()
    cur.fetchall.return_value = [{"K": 99}]
    monkeypatch.setattr(
        g,
        "snapshot",
        Mock(
            side_effect=[
                (raw(), [], "test"),
                (raw(Status=card or 0, Duration=duration, Checksum=0), ["a"], "done"),
            ]
        ),
    )
    monkeypatch.setattr(x.w, "_log_user", lambda *a: ("test", "test"))
    monkeypatch.setattr(x.w, "_log_punch_change", Mock())
    assert x.change_device(cur, n, 901, e, cards, 903, card, duration) == "done"
    sql, params = cur.execute.call_args.args
    assert "DELETE" not in sql and "[Time]" not in sql.split("OUTPUT")[0] and params["k"] == 99
    old, new = x.w._log_punch_change.call_args.args[-2:]
    assert all(new[k] == old[k] for k in old if k not in ("Status", "Duration", "Checksum"))


def test_late_manual_change(monkeypatch):
    n = names()
    e = x.describe(n, raw(), [], "before", False, 901, cards)
    cur = Mock()
    monkeypatch.setattr(g, "snapshot", lambda *a: (raw(Modify=1), ["hr"], "changed"))
    with pytest.raises(RequestConflictError):
        x.change_device(cur, n, 901, e, cards, 903)
    cur.execute.assert_not_called()


@pytest.mark.parametrize(
    "state,actor,expected",
    [
        ("missing", None, True),
        ("changed", None, False),
        ("intact", None, False),
        ("changed", 903, True),
        ("intact", 903, True),
        ("missing", 903, True),
    ],
)
def test_removal_preserves_manual(monkeypatch, state, actor, expected):
    rec = N(request_id=7, effect=dict(kind="daily", key=4), reviewer_id=None, stamp="s")
    row = dict(EmpNo=901, IsFinalApproved=True, AcceptCode=0)
    monkeypatch.setattr(lc, "check", lambda *a: row)
    monkeypatch.setattr(rm.admin, "inspect_effect", lambda *a: state)
    monkeypatch.setattr(rm, "dependent", lambda *a: True)
    monkeypatch.setattr(g, "reverse", Mock())
    monkeypatch.setattr(rm.admin, "update", Mock())
    monkeypatch.setattr(lc, "read", lambda *a: dict(row, IsFinalApproved=False))
    result = rm.remove(Mock(), names(), None, rec, 901, actor)
    assert bool(result) == expected
    assert g.reverse.call_count == int(state == "intact" and actor is not None)
    assert rm.admin.update.call_count == int(expected)


def test_approval_preserves_hourly_restore_and_ignores_only_derived_legacy(monkeypatch):
    row = dict(EmpNo=901, AcceptCode=0, _Legacy=1, _Branch=1)
    monkeypatch.setattr(lc, "check", lambda *a: row.copy())
    monkeypatch.setattr(lc, "reverse", lambda *a: a[2].update(_restored="restored"))
    after = dict(row, AcceptCode=22, _Legacy=0)
    monkeypatch.setattr(lc, "read", lambda *a: after)
    cur = Mock()
    cur.fetchall.return_value = [{"Code": 21}, {"Code": 22}]
    args = (cur, names(), None, N(request_id=1, effect={}), 901, 903, "2026-01-01")
    assert lc.finalize(*args)[1] == "restored"
    after["_Branch"] = 2
    with pytest.raises(RequestConflictError):
        lc.finalize(*args)


@pytest.mark.asyncio
@pytest.mark.parametrize("device,portal", [(False, False), (False, True), (True, False)])
async def test_external_chain_pg(monkeypatch, device, portal):
    monkeypatch.setattr(lc, "current_month", lambda: 140401)
    url = os.getenv("I18_URL")
    if not url:
        pytest.skip("isolated PG only")
    target = make_url(url)
    assert target.host == "127.0.0.1" and target.database == "faipco_i18_test" and not target.query
    engine = create_async_engine(url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    m = names().leave
    c = N(host=uuid4().hex, port=1, database_name="test", db_type=lc.s.DbType.mssql)
    try:
        async with sessions() as db:
            site = Site(code=uuid4().hex, name="Fixture")
            db.add(site)
            await db.flush()
            people = [
                Employee(site_id=site.id, personnel_code=str(k), first_name="T", last_name="F")
                for k in (901, 902, 903)
            ]
            db.add_all(people)
            await db.flush()

            async def resolve(db, site, code):
                return people[code - 901]

            monkeypatch.setattr(lc.s, "unique_source_employee", resolve)
            monkeypatch.setattr(lc.s.notification_templates, "render", AsyncMock(return_value="Test"))
            svc = N(
                db=db,
                _get_mapping_and_connection=AsyncMock(return_value=(m, c)),
                _get_kara_names=AsyncMock(return_value=names()),
                _resolve_approver_emp_no=AsyncMock(return_value=902),
                _get_hr_officer_emp_no=AsyncMock(return_value=903),
                _same_source_site_ids=AsyncMock(return_value=[site.id]),
            )
            row = raw() if device else raw(ApplicationId=65568)
            e = x.describe(names(), row, [], "test", False, 901, cards)
            monkeypatch.setattr(x, "catalog", AsyncMock(return_value=cards))
            writes = []

            def run(c, n, fn, *args):
                if fn == x.find:
                    return [] if any(r.reviewer_id for r in args[-1].values()) else [e]
                if fn == x.verify:
                    return None
                assert (fn == x.change_device and device) or (fn == x.finish_manual and portal)
                writes.append(args)
                return "new"

            monkeypatch.setattr(lc.s, "_run_kara_writeback_sync", run)
            payload = N(month=140401, proof="test", note="fixture")
            assert (await x.start(svc, people[0], payload))["stage"] == "supervisor"
            rec = await db.scalar(select(lc.Receipt).where(lc.Receipt.site_id == site.id))
            assert rec.request_id < 0
            with pytest.raises(RequestConflictError):
                await x.start(svc, people[0], payload)

            async def decide(i, stage, seq, manual=False):
                return (
                    await lc.process(
                        svc,
                        people[i],
                        rec.request_id,
                        "",
                        decision=N(site_id=site.id, stage=stage, sequence=seq, approved=True, apply_manual=manual),
                    )
                )["stage"]

            with pytest.raises(RequestConflictError):
                await decide(2, "supervisor", 1)
            monkeypatch.setattr(lc, "current_month", lambda: 140402)
            with pytest.raises(RequestConflictError):
                await decide(1, "supervisor", 1, True)
            assert await decide(1, "supervisor", 1) == "hr"
            assert len(await lc.inbox(svc, people[2])) == 1
            assert not writes
            if device or portal:
                with pytest.raises(RequestConflictError):
                    await decide(1, "hr", 2, True)
                assert await decide(2, "hr", 2, portal) == "approved"
                assert len(writes) == 1
            else:
                assert await decide(2, "hr", 2) == "execution"
                assert len(await lc.inbox(svc, people[2])) == 1
                assert await decide(2, "execution", 3) == "approved"
                assert not writes
            assert not await lc.inbox(svc, people[2])
            with pytest.raises(RequestConflictError):
                await decide(2, "hr", 2)
    finally:
        await engine.dispose()


@pytest.mark.parametrize("duration,ok", [(0, True), (30, True), (35, True), (40, False)])
def test_device_gap_enforced(monkeypatch, duration, ok):
    n = names()
    e = x.describe(n, raw(), [], "test", False, 901, cards)
    monkeypatch.setattr(x.w, "_shift_ref", lambda *a: (390, 900))
    cur = Mock()
    cur.fetchall.return_value = [dict(D=14040101, T=705, K=99)]
    if not ok:
        with pytest.raises(RequestConflictError):
            x.edit_interval(cur, n, 901, e, duration)
    else:
        span = x.edit_interval(cur, n, 901, e, duration)
        assert span["EndHour"] == 705 and span["StartHour"] == (635 if duration == 30 else 630)


@pytest.mark.parametrize("deleted", [True, False])
def test_manual_daily_final_confirmation_read_only(deleted, monkeypatch):
    n = names()
    row = dict(Emp_No=901, RefNumber=66, BranchCode=1, Type=5, Inc_Type=0, S_Date=14040101, E_Date=None)
    e = x.describe(n, row, ["manual"], "test", True, 901, cards)
    cur = Mock()
    cur.fetchall.return_value = [] if deleted else [{"K": 66}]
    monkeypatch.setattr(g, "snapshot", lambda *a: (row, ["manual"], "test"))
    if deleted:
        x.verify(cur, n, 901, e, cards, True)
    else:
        with pytest.raises(RequestConflictError):
            x.verify(cur, n, 901, e, cards, True)
    assert all(call.args[0].startswith("SELECT") for call in cur.execute.call_args_list)


def test_remove_only_verified_key(monkeypatch):
    n = names()
    rec = N(request_id=7, effect=dict(kind="daily", key=4), reviewer_id=None, stamp="s")
    row = dict(EmpNo=901, IsFinalApproved=True, AcceptCode=0)
    monkeypatch.setattr(lc, "check", lambda *a: row)
    monkeypatch.setattr(rm.admin, "inspect_effect", lambda *a: "missing")
    monkeypatch.setattr(rm, "dependent", lambda *a: False)
    monkeypatch.setattr(lc.s, "_branch_filter_sql", lambda *a: ("", {}))
    monkeypatch.setattr(lc.s, "_quote", lambda db, k: k)
    n.leave.emp_no_column = "Emp_No"
    cur = Mock()
    cur.fetchall.return_value = [{"Rid": 7}]
    assert rm.remove(cur, n, N(db_type="test"), rec, 901) == ("s", "missing", None, False)
    assert cur.execute.call_args.args[1] == {"r": 7, "e": 901}
    cur.fetchall.return_value = []
    with pytest.raises(RequestConflictError):
        rm.remove(cur, n, N(db_type="test"), rec, 901)


def test_legacy_or_pending_cannot_remove():
    for effect, reviewer in [
        ({"kind": "daily", "legacy": True}, None),
        ({"kind": "hourly"}, 2),
        ({"kind": "external"}, None),
    ]:
        assert not rm.allowed(N(request_id=7, effect=effect, reviewer_id=reviewer))


@pytest.mark.parametrize(
    "start,end,allowed",
    [
        (14040101, 14040130, True),
        (14040131, None, True),
        (14031230, 14040101, False),
        (14040201, None, False),
        (14040101, 14040201, False),
    ],
)
def test_jalali_month_gate(monkeypatch, start, end, allowed):
    monkeypatch.setattr(lc, "current_month", lambda: 140401)
    assert lc.current_range(start, end) == allowed
    if not allowed:
        with pytest.raises(lc.s.LeaveRequestError):
            lc.check_month(start, end)


@pytest.mark.parametrize(
    "fields",
    [
        dict(Status=0, Modify=1),
        dict(Modify=1),
        dict(ApplicationId=1, DeviceNumber=None),
        dict(ApplicationId=65537),
    ],
)
def test_manual_punch_never_offered(fields):
    cur = Mock()
    assert x.classify(cur, names(), raw(**fields), ["manual"], "test", False, 901, cards) is None
    cur.execute.assert_not_called()


def test_manual_hourly_insertion_not_edit():
    cur = Mock()
    cur.fetchall.return_value = [dict(OldT=None, NewT=705, OldS=None, NewS=17)]
    assert not x.classify(cur, names(), raw(ApplicationId=1), ["manual"], "test", False, 901, cards)
    cur.fetchall.return_value = [dict(OldT=705, NewT=705, OldS=0, NewS=17)]
    assert (
        x.classify(cur, names(), raw(ApplicationId=65568), ["manual"], "test", False, 901, cards)["origin"]
        == "manual"
    )


@pytest.mark.parametrize("case", ["valid", "missing", "changed", "ambiguous_user", "self"])
def test_hr_daily_only_exact_original(monkeypatch, case):
    n = names()
    n.leave.card_lookup_desc_column = "Title"
    cur = Mock()
    cur.fetchall.return_value = [{"Title": "غیبت ثبت شده"}]
    row = dict(
        Emp_No=901,
        RefNumber=66,
        BranchCode=1,
        Type=5,
        Inc_Type=None,
        S_Date=14040101,
        E_Date=None,
        S_DateStandard=None,
        E_DateStandard=None,
        Requested=1,
        StandardRequested=0,
        Issue_Date=14040101,
        Babat="",
        SerialNumber=None,
    )
    e = x.classify(cur, n, row, [], "test", True, 901, cards)
    assert e["title"] == "غیبت"
    monkeypatch.setattr(g, "snapshot", lambda *a: (row, [], "changed" if case == "changed" else "test"))
    cur.fetchall.side_effect = [
        [] if case == "missing" else [{"K": 66}],
        [{"Title": "غیبت"}],
        [] if case == "ambiguous_user" else [dict(UIDKey="actor", LoginName="actor")],
        [{"Removed": 66}],
        [],
    ]
    if case in ("changed", "ambiguous_user", "self"):
        with pytest.raises(RequestConflictError):
            x.finish_manual(cur, n, 901, e, cards, 901 if case == "self" else 903)
    else:
        assert x.finish_manual(cur, n, 901, e, cards, 903) == ("removed" if case == "valid" else "already_removed")
    sql = [a.args[0] for a in cur.execute.call_args_list]
    assert sum(q.startswith("DELETE") for q in sql) == int(case == "valid")
    assert sum(q.startswith("INSERT") for q in sql) == int(case == "valid")
    assert not any("DataFile" in q for q in sql)


@pytest.mark.parametrize("t,expected", [(351, False), (401, True), (450, True), (510, True), (515, True)])
def test_marked_gap_not_constrained_by_tolerance(t, expected):
    from app.services.leave_effects import direct_match

    request = dict(CardNo=17, StartHour=630, EndHour=815, _Branch=1)
    punch = dict(Status=17, Duration=0, DeviceNumber=2, ApplicationId=32, Edited=0, HasLog=0, BranchCode=1)
    assert bool(direct_match(request, [(t, punch)], (390, 900))) == expected
    for changes in [dict(HasLog=1), dict(Edited=1), dict(BranchCode=2), dict(Status=9)]:
        assert not direct_match(request, [(t, dict(punch, **changes))], (390, 900))
    assert not direct_match(request, [(t, punch), (t, punch)], (390, 900))


def test_device_already_marked_does_not_write_second_punch(monkeypatch):
    w = x.w
    monkeypatch.setattr(w, "_apply_hourly", lambda *a: pytest.fail("double write"))
    monkeypatch.setattr(w, "get_sec_no", lambda *a: None)
    cur = Mock()
    assert (
        w.apply_on_approval(cur, names(), dict(_direct=True, RequestId=1, StartHour=700, EndHour=900), 903, 4, 1)
        == 8
    )
    assert cur.execute.call_count == 1 and "WF_Requests" in cur.execute.call_args.args[0]


@pytest.mark.asyncio
async def test_admin_removal_closes_open_cancellation_with_requester_message(monkeypatch):
    def person(i):
        return N(id=i, site_id=1, personnel_code=str(100+i), first_name="T", last_name="X",
                 is_active=True, is_enabled=True)

    owner, manager = person(1), person(2)
    db = N(get=AsyncMock(side_effect=[owner, manager]), add=Mock(), flush=AsyncMock(), commit=AsyncMock())
    svc = N(db=db, _same_source_site_ids=AsyncMock(return_value=[1]))
    rec = N(request_id=13, site_id=1, employee_id=1, source="source", effect={"kind":"listing"},
            stamp="proof", reviewer_id=2, history=[dict(stage="supervisor", actor=1,
            request=lc.snapshot_row(dict(RequestId=13, StartDate=lc.s.kara_wb.kara_now())))])
    monkeypatch.setattr(lc, "source", lambda *args: "source")
    monkeypatch.setattr(lc.s, "unique_source_employee", AsyncMock(side_effect=[owner,manager]))
    monkeypatch.setattr(lc.s, "_run_kara_writeback_sync", lambda *a: ("proof", "listing", None, True))
    monkeypatch.setattr(lc.s.LeaveRequestService, "_push_vars", AsyncMock(return_value={"note":"test"}))
    sent = AsyncMock()
    monkeypatch.setattr(lc, "notify", sent)
    assert await rm.apply(svc, None, names(), rec, N(id=4, employee_id=2))
    assert rec.reviewer_id is None and rec.effect["kind"] == "deleted"
    assert sent.await_args.args[2:5] == (1, "rejected", 2)
