"""Simulated attendance, no SQL Server connection or delivery provider."""

from datetime import date
from types import SimpleNamespace as N
from unittest.mock import Mock
import pytest
from app.services import leave_admin as admin, leave_guard as guard, leave_cancellation as lc
from app.services import kara_attendance_writeback as w
from app.services.kara_schema import KaraNames, LEAVE_SCHEMA_DEFAULTS, ATTENDANCE_SCHEMA_DEFAULTS
from app.services.leave_effects import covered, observe
from app.services.kara_request_conflicts import RequestConflictError


def hourly():
    return dict(
        RequestId=31,
        EmpNo=900,
        CardNo=17,
        StartHour=630,
        EndHour=700,
        Duration="30",
        StartDate=date(2026, 1, 1),
        OperationsID=5,
        IsFinalApproved=True,
        AcceptCode=8,
        _Branch=1,
        _branch=1,
    )


def names():
    return KaraNames(
        N(
            site_id=3,
            kara_schema=LEAVE_SCHEMA_DEFAULTS,
            application_id_value=4,
            is_final_approved_column="IsFinalApproved",
            approval_by_manager_column="ApprovalByManagerEmpNo",
            approval_date_column="ApprovalDate",
            duration_column="Duration",
            description_column="Description",
            start_date_column="StartDate",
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


@pytest.mark.parametrize(
    "minute,status,duration,result",
    [
        (420, 17, 0, True),
        (420, 17, 30, True),
        (420, 17, 20, False),
        (419, 17, 30, False),
        (420, 18, 30, False),
        (420, 0, 30, False),
        (420, 17, 99, False),
    ],
)
def test_device_card_must_cover_whole_request(minute, status, duration, result):
    assert covered(hourly(), [(minute, dict(Status=status, Duration=duration))], (390, 900)) == result


def test_card_does_not_change_raw_code_or_create_ownership(monkeypatch):
    row = hourly()
    cur = Mock()
    cur.fetchall.return_value = [
        dict(EmpNo=900, JDay=w._jalali_int(row["StartDate"]), PunchTime=700, Status=17, Duration=0, BranchCode=1)
    ]
    monkeypatch.setattr(w, "_shift_ref", lambda *a: (390, 900))
    observe(cur, names(), [row])
    assert row["_coverage"] == "external" and row["AcceptCode"] == 8 and "_effect" not in row
    assert lc.s._normalize_row(row)["coverage"] == "external"
    assert all(call.args[0].startswith("SELECT") for call in cur.execute.call_args_list)
    cur.fetchall.return_value[0]["BranchCode"] = 2
    observe(cur, names(), [row])
    assert row["_coverage"] == "unverified"


@pytest.mark.parametrize(
    "app,edited,reader,logs,expected",
    [
        (32, 0, True, [], 0),
        (1, 0, True, [], 0),
        (1, 0, False, [], 8),
        (1, 1, True, [], 8),
        (32, 1, True, [], 8),
        (32, 0, True, ["manual"], 8),
        (65568, 0, True, [], 8),
    ],
)
def test_start_of_shift(monkeypatch, app, edited, reader, logs, expected):
    monkeypatch.setenv("FAIPCO_KARA_APP1_READERS", "3:1:6")
    req = hourly()
    day = req["StartDate"]
    raw = dict(
        Id=7,
        Emp_No=900,
        Date=w._jalali_int(day),
        Time=700,
        Status=0,
        ApplicationId=app,
        Modify=edited,
        DeviceNumber=6,
        Duration=0,
        BranchCode=1,
        Checksum=123,
    )
    cur = Mock()
    cur.fetchall.return_value = [dict(raw, DateInt=raw["Date"])]
    cur.fetchone.return_value = reader
    monkeypatch.setattr(w, "_shift_ref", lambda *a: (390, 900))
    monkeypatch.setattr(guard, "snapshot", lambda *a: (raw, logs, "live"))
    update = Mock()
    monkeypatch.setattr(w, "_update_punch", update)
    monkeypatch.setattr(w, "_set_io_time", Mock())
    monkeypatch.setattr(guard, "record", Mock())
    assert w._apply_hourly(cur, names(), req, 900, 17, day, "", "", 4, 0, 0) == expected
    assert update.call_count == int(expected == 0)
    if expected == 0:
        assert update.call_args.args[5:7] == (17, 30)


@pytest.mark.parametrize("state", ["missing", "changed", "unowned", "intact"])
def test_admin_close_never_touches_attendance(monkeypatch, state):
    row = dict(hourly(), AcceptCode=0)
    rec = N(request_id=31, effect={"kind": "hourly"})
    monkeypatch.setattr(lc, "check", lambda *a: row.copy())
    monkeypatch.setattr(admin, "inspect_effect", lambda *a: state)
    monkeypatch.setattr(guard, "reverse", lambda *a: pytest.fail("unexpected reversal"))
    monkeypatch.setattr(lc, "wf_stamp", lambda *a: "verified")
    monkeypatch.setattr(lc, "read", lambda *a: row.copy())
    monkeypatch.setattr(admin, "update", lambda *a: row.update(a[-1]))
    cur = Mock()
    if state == "intact":
        with pytest.raises(RequestConflictError):
            admin.edit(cur, names(), None, rec, row, {}, set(), 902, None, True)
        assert row["IsFinalApproved"]
    else:
        final, effect, _ = admin.edit(cur, names(), None, rec, row, {}, set(), 902, None, True)
        assert effect["kind"] == "closed" and final["IsFinalApproved"] is False
    cur.execute.assert_not_called()


def test_legacy_registration_never_claims_an_applied_row():
    assert not lc.legacy_kind(hourly())
    assert lc.legacy_kind(dict(hourly(), _Legacy=1)) == "waiting"
    assert lc.legacy_kind(dict(hourly(), _Legacy=1, AcceptCode=0)) == "unowned"
    assert not lc.legacy_kind(dict(hourly(), _Legacy=1, AcceptCode=22))


@pytest.mark.asyncio
async def test_second_punch_conflict_rolls_back_first(monkeypatch):
    conn = Mock()
    monkeypatch.setattr(lc.s, "_connect", lambda c: conn)

    def insert(c, m, v, **kw):
        assert kw["shared"] == conn
        if v == 2:
            raise RequestConflictError("manual")
        return 1

    monkeypatch.setattr(lc.s, "_insert_request_sync", insert)
    with pytest.raises(RequestConflictError):
        await lc.insert_batch(None, None, None, None, [1, 2], set())
    conn.commit.assert_not_called()
    conn.rollback.assert_called_once()


@pytest.mark.parametrize("configured", ["", "4:1:6", "3:2:6", "3:1:7"])
def test_shared_reader_does_not_authorize_manual_source(monkeypatch, configured):
    req = hourly()
    monkeypatch.setenv("FAIPCO_KARA_APP1_READERS", configured)
    day = req["StartDate"]
    raw = dict(
        Id=7,
        Emp_No=900,
        Date=w._jalali_int(day),
        Time=700,
        Status=0,
        ApplicationId=1,
        Modify=0,
        DeviceNumber=6,
        Duration=0,
        BranchCode=1,
        Checksum=123,
    )
    cur = Mock()
    cur.fetchall.return_value = [dict(raw, DateInt=raw["Date"])]
    cur.fetchone.return_value = True
    monkeypatch.setattr(w, "_shift_ref", lambda *a: (390, 900))
    monkeypatch.setattr(guard, "snapshot", lambda *a: (raw, [], "live"))
    monkeypatch.setattr(w, "_update_punch", lambda *a: pytest.fail("unverified reader"))
    assert w._apply_hourly(cur, names(), req, 900, 17, day, "", "", 4, 0, 0) == 8


@pytest.mark.parametrize("failure", ["manual", "missing_punch"])
def test_admin_edit_rollback_after_reversal(monkeypatch, failure):
    from unittest.mock import MagicMock

    conn = MagicMock()
    monkeypatch.setattr(lc.s, "_connect", lambda c: conn)
    row = dict(hourly(), AcceptCode=0)
    rec = N(request_id=31, effect={"kind": "hourly"})
    monkeypatch.setattr(lc, "check", lambda *a: row.copy())
    monkeypatch.setattr(admin, "inspect_effect", lambda *a: "intact")
    reverse = Mock()
    monkeypatch.setattr(guard, "reverse", reverse)
    monkeypatch.setattr(lc, "read", lambda *a: row.copy())
    monkeypatch.setattr(admin, "update", lambda *a: row.update(a[-1]))

    def validate(*args):
        if failure == "manual":
            raise RequestConflictError("manual")

    monkeypatch.setattr(admin, "validate", validate)
    monkeypatch.setattr(w, "apply_on_approval", lambda *a: 8)
    with pytest.raises(RequestConflictError):
        lc.s._run_kara_writeback_sync(
            None, names(), admin.edit, None, rec, row, {"StartHour": 615}, set(), 902, None, False
        )
    reverse.assert_called_once()
    conn.commit.assert_not_called()
    conn.rollback.assert_called_once()
