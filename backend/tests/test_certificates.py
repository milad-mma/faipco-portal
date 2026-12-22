"""No database or notification provider required."""

import pytest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock
from fastapi import HTTPException
from unittest.mock import patch
from cryptography.fernet import Fernet
import os, secrets

with patch.dict(
    os.environ,
    {
        k: v
        for k, v in {
            "DATABASE_URL": "postgresql+asyncpg://localhost/certificates_unit_test",
            "SECRET_KEY": secrets.token_hex(32),
            "DB_CREDENTIALS_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        }.items()
        if k not in os.environ
    },
):
    from app.api.v1.endpoints import certificates as c
    from app.services.family_service import FamilyService
from app.schemas.family import FamilyProfileIn, FamilyProfileOut


def test_family_separate():
    p = FamilyProfileIn(
        employee_father_name="الف",
        members=[dict(member_type="spouse", father_name="ب")],
    )
    assert p.members[0].father_name == "ب"
    assert FamilyProfileOut(id=1, status="approved").employee_father_name is None
    profile = c.FamilyProfile(
        employee_father_name=p.employee_father_name, members=[], documents=[]
    )
    assert FamilyService.snapshot(profile)["employee_father_name"] == "الف"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["deduction", "employment"])
@pytest.mark.parametrize(
    "profile,expected",
    [
        (None, "پدر دستی"),
        (
            Obj(approved_data={}, status="approved", employee_father_name=None),
            "پدر دستی",
        ),
        (
            Obj(
                approved_data={"employee_father_name": "تأییدشده"},
                status="pending",
                employee_father_name="جدید",
            ),
            "تأییدشده",
        ),
        (
            Obj(approved_data={}, status="pending", employee_father_name="ثبت شده"),
            "ثبت شده",
        ),
        (
            Obj(approved_data={}, status="rejected", employee_father_name="مردود"),
            "پدر دستی",
        ),
    ],
)
async def test_source(profile, expected, kind):
    e = c.E(id=3, first_name="نام", last_name="نمونه")
    identity = await c.identity(Obj(scalar=AsyncMock(side_effect=[profile, None])), e)
    f = c.Form(kind=kind, recipient="بانک", reason="تست", father="پدر دستی")
    assert c.details(identity, f)["father"] == expected
    if expected == "پدر دستی":
        f.father = " "
        with pytest.raises(HTTPException):
            c.details(identity, f)


@pytest.mark.asyncio
async def test_manual_on_behalf(monkeypatch):
    subject = c.E(id=13, site_id=2, is_active=True, is_enabled=True)
    u = c.User(id=2, employee_id=4)
    db = Obj(get=AsyncMock(return_value=subject))
    monkeypatch.setattr(c, "scope", AsyncMock(return_value=False))
    with pytest.raises(HTTPException):
        await c.employee(db, u, 13)
    monkeypatch.setattr(c, "scope", AsyncMock(return_value=True))
    assert (await c.employee(db, u, 13)).id == 13


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["optional", "required"])
async def test_flow(monkeypatch, mode):
    monkeypatch.setattr(
        c, "available", AsyncMock(side_effect=lambda db, ids, sid=None: sorted(ids))
    )
    monkeypatch.setattr(
        c,
        "policy",
        AsyncMock(
            side_effect=lambda db, sid: c.Settings(
                enabled=True, hr=[8, 9] if sid == 2 else [2, 3]
            )
        ),
    )
    monkeypatch.setattr(c, "enqueue_event_push", AsyncMock())
    monkeypatch.setattr(
        c.LoanService, "resolve_unit_manager", AsyncMock(return_value=None)
    )
    p = c.Settings(enabled=True, manager=1, hr=[2, 3], destination=2, deduction=mode)
    e = c.E(id=1, site_id=1)
    route = await c.workflow(None, e, "deduction", p)
    if mode == "required":
        assert [s["key"] for s in route] == ["hr", "issueHQ"] and route[0][
            "mandatory_referral"
        ]
    else:
        assert [s["key"] for s in route] == ["issue"]
    r = c.C(
        id=1,
        site_id=1,
        employee_id=1,
        history=[],
        state="pending",
        actors=[2, 3],
        route=route,
        info={"kind": "deduction", "numbering": "auto"},
    )
    db = Obj(
        add=Mock(),
        scalar=AsyncMock(return_value=r),
        scalars=AsyncMock(return_value=[1]),
        flush=AsyncMock(),
        commit=AsyncMock(),
    )

    async def act(id, action, version):
        await c.act(
            1,
            c.Action(action=action, version=version),
            db,
            c.User(id=id, employee_id=id),
        )

    with pytest.raises(HTTPException):
        await act(1, "approve", 0)
    if mode == "required":
        with pytest.raises(HTTPException):
            await act(3, "issue", 0)
    with pytest.raises(HTTPException):
        await act(3, "approve", 0)
    await act(3, "refer", 0)
    assert r.history[-1]["combined"]
    assert r.actors == [8, 9]
    await act(8, "issue", 1)
    assert not r.serial_no and r.state == "transit"
    with pytest.raises(HTTPException):
        await c.act(
            1,
            c.Action(action="request_void", version=2, note="دلیل"),
            db,
            c.User(id=1, employee_id=1),
        )
    db.add.assert_not_called()
    assert r.actors == [2, 3]
    with pytest.raises(HTTPException):
        await act(2, "deliver", 2)
    with pytest.raises(HTTPException):
        await act(8, "receive", 2)
    await act(2, "receive", 2)
    assert r.state == "issued"
    with pytest.raises(HTTPException):
        await act(9, "deliver", 3)
    await act(3, "deliver", 3)
    assert r.state == "delivered" and not r.actors
    assert c.enqueue_event_push.await_count == 4
    db.add.assert_called_once()
    notice = db.add.call_args.args[0]
    assert [t.target_id for t in notice.targets] == [r.employee_id]
    assert "شماره" not in notice.body
    assert [x.kwargs["event_key"] for x in c.enqueue_event_push.await_args_list] == [
        "dispatch:certificate:1:1:pending",
        "dispatch:certificate:1:2:transit",
        "dispatch:certificate:1:3:issued",
        "dispatch:certificate:1:4:delivered",
    ]
    p.deduction = "required"
    assert [s["key"] for s in await c.workflow(None, e, "deduction", p)] == [
        "hr",
        "issueHQ",
    ]
    e.id = 10
    with pytest.raises(HTTPException):
        await c.workflow(None, e, "deduction", p)


def test_progress_including_old_requests():
    r = Obj(
        history=[{"action": "submit"}, {"action": "approve"}],
        route=[{"key": "hr"}, {"key": "issue"}],
        state="pending",
    )
    assert [s["role"] for s in c.progress(r)] == [
        "submit",
        "approval",
        "hr",
        "issue",
        "delivery",
    ]
    r.history.extend(
        [
            {"action": "return", "stage": "hr"},
            {"action": "resubmit"},
            {"action": "reject", "stage": "unit"},
        ]
    )
    r.state = "rejected"
    r.route = []
    assert c.progress(r) == [
        dict(role="submit", state="done"),
        dict(role="unit", state="current", decision="reject"),
    ]


@pytest.mark.asyncio
async def test_certificate_gate(monkeypatch):
    emp = Obj(id=31)
    monkeypatch.setattr(c, "employee", AsyncMock(return_value=emp))
    check = AsyncMock(
        side_effect=c.AccessGateBlocked("ابتدا اطلاعیه‌ها را بخوانید", "unread_notices")
    )
    monkeypatch.setattr(c.AccessGateService, "check", check)
    user = Obj(employee_id=31)
    form = c.Form(kind="employment", recipient="بانک", reason="تست")
    with pytest.raises(HTTPException) as exc:
        await c.submit(form, Mock(), user, 31)
    assert exc.value.status_code == 403
    check.assert_awaited_once_with(user, "certificate_request")
    r = Obj(employee_id=31, state="returned", history=[], route=[])
    with pytest.raises(HTTPException) as exc:
        await c.act(
            9,
            c.Action(version=0, action="resubmit", form=form),
            Obj(scalar=AsyncMock(return_value=r)),
            user,
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_certificate_decisions():
    name = await c.actor_name(
        Obj(scalar=AsyncMock(return_value="نام جدید")), Obj(employee_id=9)
    )
    r = Obj(
        history=[
            dict(action="approve", stage="unit", user=1, actor="کاربر 1"),
            dict(action="reject", stage="hr", actor=name),
        ],
        route=[],
        state="rejected",
    )
    steps = c.progress(r, {1: "نام قبلی"})
    assert [x["person"] for x in steps] == ["نام قبلی", "نام جدید"]
    assert steps[-1]["decision"] == "reject"


@pytest.mark.asyncio
async def test_certificate_wait_and_recheck(monkeypatch):
    from app.services import push_dispatch as d
    from app.services.push_audience import restrict_business_audience

    now = d.utcnow()
    job = Obj(
        key="dispatch:certificate:31:1:issued",
        user_ids=[],
        notice_id=None,
        initialized=False,
        last_error="certificate_account:7",
        deadline_at=now + d.RETRY_WINDOW,
    )
    r = Obj(
        state="issued", employee_id=7, history=[dict(action="issue")], commitment=None
    )
    db = Obj(
        get=AsyncMock(return_value=r), scalars=AsyncMock(side_effect=[[], [12], [12]])
    )
    assert d.can_defer(job)
    await d.process_job(db, job, now)
    assert job.next_attempt_at == now + d.DEVICE_WAIT_INTERVAL
    init = AsyncMock()
    monkeypatch.setattr(d, "initialize_job", init)
    await d.process_job(db, job, job.next_attempt_at)
    assert init.await_args.args[2] == {12}
    r.state = "delivered"
    assert not await restrict_business_audience(db, job)
    job.key = "dispatch:certificate:31:1:pending"
    r.state = "pending"
    r.history.append(dict(action="approve"))
    assert not await restrict_business_audience(db, job)


@pytest.mark.asyncio
async def test_certificate_messages(monkeypatch):
    row = Obj(policy={"hr": [9], "messages": {"issued": "سابق"}})
    monkeypatch.setattr(c, "scope", AsyncMock(return_value=True))
    monkeypatch.setattr(c, "locked_policy", AsyncMock(return_value=row))
    db = Obj(get=AsyncMock(return_value=True), commit=AsyncMock())
    rows = await c.save_messages(2, {"issued_body": "گواهی {name}"}, db, None)
    assert (
        len(rows) == 19
        and row.policy["messages"]["issued"] == "سابق"
        and row.policy["hr"] == [9]
    )
    with pytest.raises(HTTPException):
        await c.save_messages(2, {"pending": "{serial}"}, db, None)
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_certificate_first_login_job():
    from app.services import push_dispatch as d

    db = Obj(execute=AsyncMock())
    await d.enqueue_event_push(
        db,
        [],
        "/certificates?id=52",
        "متن",
        event_key="dispatch:certificate:52:2:issued",
        certificate_employee_id=36,
    )
    params = db.execute.await_args.args[0].compile().params
    assert params["status"] == "pending" and params["initialized"] is False
    assert params["last_error"] == "certificate_account:36"
    assert params["body"] == "متن"


@pytest.mark.asyncio
async def test_joint_role_and_cancellation(monkeypatch):
    p = c.Settings(enabled=True, hr=[2], manager=3)
    monkeypatch.setattr(c, "policy", AsyncMock(return_value=p))
    monkeypatch.setattr(
        c, "available", AsyncMock(side_effect=lambda db, ids, sid=None: sorted(ids))
    )
    monkeypatch.setattr(
        c.LoanService, "resolve_unit_manager", AsyncMock(return_value=3)
    )
    monkeypatch.setattr(c, "enqueue_event_push", AsyncMock())
    route = await c.workflow(None, c.E(id=1, site_id=1), "employment", p)
    assert [s["key"] for s in route] == ["unit", "issue"]
    r = c.C(
        id=1,
        employee_id=1,
        site_id=1,
        actors=[3],
        route=route,
        history=[],
        state="pending",
        info={"kind": "employment", "name": "نمونه"},
    )
    db = Obj(
        add=Mock(),
        scalar=AsyncMock(return_value=r),
        scalars=AsyncMock(return_value=[1]),
        flush=AsyncMock(),
        commit=AsyncMock(),
    )

    async def act(user, action):
        await c.act(
            1,
            c.Action(action=action, version=len(r.history), note="علت"),
            db,
            c.User(id=user, employee_id=user),
        )

    with pytest.raises(HTTPException):
        await act(2, "withdraw")
    await act(3, "approve")
    with pytest.raises(HTTPException):
        await act(1, "withdraw")
    await act(1, "request_void")
    assert r.state == "void_pending"
    with pytest.raises(HTTPException):
        await act(1, "approve_void")
    await act(2, "deny_void")
    assert r.state == "pending" and r.route == route[1:]
    await act(2, "issue")
    assert r.state == "issued" and not r.serial_no
    with pytest.raises(HTTPException):
        await act(1, "request_void")
    assert r.state == "issued"
    r.route = [dict(key="voidReview", ids=[2], previous="issued"), *r.route]
    r.state = "void_pending"
    with pytest.raises(HTTPException):
        await act(2, "approve_void")
    await act(2, "deny_void")
    assert r.state == "issued"
    assert all("نمونه" in call.args[3] for call in c.enqueue_event_push.await_args_list)
    r.history = []
    r.route = route
    r.actors = [3]
    r.state = "pending"
    r.commitment = None
    await act(1, "withdraw")
    assert r.state == "withdrawn" and not r.actors


@pytest.mark.asyncio
async def test_hq_push_is_not_pickup():
    from app.services.push_audience import restrict_business_audience

    r = Obj(
        state="issued",
        employee_id=7,
        history=[dict(action="issue", stage="issueHQ")],
        commitment=None,
    )
    db = Obj(get=AsyncMock(return_value=r), scalars=AsyncMock(return_value=[12]))
    job = Obj(key="dispatch:certificate:31:1:issued", user_ids=[12])
    assert not await restrict_business_audience(db, job)
    job.key = "dispatch:certificate:31:1:transit"
    r.state = "transit"
    r.actors = [8]
    assert await restrict_business_audience(db, job) == {12}
    r.history.append(dict(action="receive"))
    r.state = "issued"
    assert not await restrict_business_audience(db, job)
    job.key = "dispatch:certificate:31:2:issued"
    assert await restrict_business_audience(db, job) == {12}


def test_old_messages_and_name():
    from app.services.certificate_messages import normalized, render

    texts = normalized(
        {
            "issued": "گواهی شماره {id} آماده تحویل حضوری است.",
            "issued_body": "گواهی شماره {serial} آماده است.",
        }
    )
    assert "{serial}" not in texts["issued_body"]
    assert "{id}" not in texts["issued"]
    assert "نمونه" in render(
        texts["issued"], Obj(id=1, info={"kind": "employment", "name": "نمونه"})
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["employment", "deduction"])
async def test_single_hr_duties_and_optional_fallback(monkeypatch, kind):
    p = c.Settings(
        enabled=True,
        hr=[1],
        manager=4,
        destination=2,
        employment="optional",
        deduction="optional",
    )
    central = c.Settings(enabled=False, hr=[9])
    monkeypatch.setattr(
        c, "policy", AsyncMock(side_effect=lambda db, sid: p if sid == 1 else central)
    )
    monkeypatch.setattr(
        c, "available", AsyncMock(side_effect=lambda db, ids, sid=None: sorted(ids))
    )
    monkeypatch.setattr(
        c.LoanService, "resolve_unit_manager", AsyncMock(return_value=2)
    )
    monkeypatch.setattr(c, "enqueue_event_push", AsyncMock())
    emp = c.E(id=1, site_id=1)
    route = await c.workflow(None, emp, kind, p)
    assert [s["key"] for s in route] == ["unit", "manager", "issue"]
    assert route[-1]["ids"] == [1] and not route[-1]["remote"]
    r = c.C(
        id=11,
        site_id=1,
        employee_id=1,
        route=route,
        actors=[2],
        history=[],
        state="pending",
        info={"kind": kind, "name": "متقاضی"},
    )
    db = Obj(
        add=Mock(),
        scalar=AsyncMock(return_value=r),
        scalars=AsyncMock(return_value=[1]),
        flush=AsyncMock(),
        commit=AsyncMock(),
    )

    async def act(i, k):
        await c.act(
            11,
            c.Action(version=len(r.history), action=k, note="علت"),
            db,
            c.User(id=i, employee_id=i),
        )

    with pytest.raises(HTTPException):
        await act(1, "approve")
    await act(2, "approve")
    await act(4, "approve")
    for action in ("reject", "return", "approve", "refer"):
        with pytest.raises(HTTPException):
            await act(1, action)
    await act(1, "request_void")
    assert r.actors == [4]
    with pytest.raises(HTTPException):
        await act(1, "approve_void")
    await act(4, "deny_void")
    await act(1, "issue")
    await act(1, "deliver")
    with pytest.raises(HTTPException):
        await act(1, "request_void")
    p.hr = [1, 3]
    assert (await c.workflow(None, emp, kind, p))[-1]["ids"] == [3]
    setattr(p, kind, "required")
    with pytest.raises(HTTPException):
        await c.workflow(None, emp, kind, p)
    central.enabled = True
    assert [s["key"] for s in await c.workflow(None, emp, kind, p)] == [
        "unit",
        "manager",
        "hr",
        "issueHQ",
    ]
    p.steps.remove("hr")
    assert [s["key"] for s in await c.workflow(None, emp, kind, p)] == [
        "unit",
        "manager",
        "issueHQ",
    ]
    p.steps.append("hr")
    p.hr = [1]
    r.route = await c.workflow(None, emp, kind, p)
    assert [s["key"] for s in r.route] == ["unit", "manager", "issueHQ"]
    r.route = r.route[-1:]
    r.actors = [9]
    r.state = "pending"
    r.commitment = None
    await act(9, "issue")
    assert r.actors == [1] and r.state == "transit"
    await act(1, "receive")
    await act(1, "deliver")
    assert r.state == "delivered"


@pytest.mark.asyncio
async def test_form_replay_bound_to_employee(monkeypatch):
    from uuid import uuid4

    actor = Obj(id=8, employee_id=8)
    form = c.Form(kind="employment", recipient="بانک", reason="ارائه")
    monkeypatch.setattr(
        c, "employee", AsyncMock(side_effect=lambda db, u, i: Obj(id=i, site_id=1))
    )
    monkeypatch.setattr(c, "identity", AsyncMock(return_value={"father": "نمونه"}))
    monkeypatch.setattr(c, "policy", AsyncMock(return_value=c.Settings()))
    monkeypatch.setattr(
        c, "workflow", AsyncMock(return_value=[{"ids": [9], "key": "issue"}])
    )
    record = AsyncMock()
    monkeypatch.setattr(c, "record", record)
    db = Obj(
        execute=AsyncMock(),
        scalar=AsyncMock(return_value=None),
        commit=AsyncMock(),
        add=Mock(),
    )
    token = uuid4()
    await c.submit(form, db, actor, 1, token)
    r = db.add.call_args.args[0]
    r.id = 15
    db.scalar.return_value = r
    assert await c.submit(form, db, actor, 1, token) == {"id": 15}
    with pytest.raises(HTTPException) as ex:
        await c.submit(form, db, actor, 2, token)
    assert ex.value.status_code == 409
    record.assert_awaited_once()


def test_pickup_message_only_when_ready():
    from app.services.certificate_messages import render, normalized

    r = Obj(
        id=1,
        state="issued",
        info={"kind": "employment", "origin_delivery": True},
        history=[],
    )
    texts = normalized(
        {"issued": "متن سفارشی {pickup_office}", "issued_title": "عنوان من"}
    )
    assert texts["issued_title"] == "عنوان من"
    assert render(texts["issued"], r, "دفتر") == "متن سفارشی دفتر"
    for state in ("issued", "pending", "transit", "delivered"):
        r.state = state
        assert ("صفادشت" in render(texts["denied"], r, "صفادشت", "denied")) == (
            state == "issued"
        )


@pytest.mark.asyncio
async def test_replace_moved_receiver(monkeypatch):
    r = c.C(
        id=4,
        site_id=1,
        employee_id=5,
        route=[{"key": "receive", "ids": [8]}],
        actors=[8],
        history=[],
        state="transit",
        info={"kind": "employment"},
    )
    db = Obj(
        scalar=AsyncMock(return_value=r),
        get=AsyncMock(
            side_effect=lambda model, i: Obj(
                site_id=3 if i == 8 else 1, first_name="نام", last_name="نمونه"
            )
        ),
        commit=AsyncMock(),
        flush=AsyncMock(),
        scalars=AsyncMock(return_value=[6]),
    )
    monkeypatch.setattr(
        c, "scope", AsyncMock(side_effect=lambda db, u, key, sid: sid == 1)
    )
    monkeypatch.setattr(
        c,
        "available",
        AsyncMock(
            side_effect=lambda db, ids, sid=None: [6] if sid == 1 and 6 in ids else []
        ),
    )
    monkeypatch.setattr(c, "policy", AsyncMock(return_value=c.Settings()))
    monkeypatch.setattr(c, "enqueue_event_push", AsyncMock())
    await c.act(
        4,
        c.Action(version=0, action="transfer", old=8, new=6),
        db,
        c.User(id=2, employee_id=2),
    )
    assert r.actors == [6]


def test_old_route_folds_only_matching_assignments():
    hr = dict(key="hr", ids=[2])
    issue = dict(key="issue", ids=[2])
    manager = dict(key="manager", ids=[3])
    assert c.effective_route([hr, issue]) == [issue]
    assert c.effective_route([hr, manager, issue]) == [hr, manager, issue]
    assert len(c.effective_route([hr, {**issue, "ids": [4]}])) == 2
    hq = dict(key="hq", ids=[5], site=2)
    final = {**hq, "key": "issueHQ"}
    assert c.effective_route([hr, hq, final]) == [
        {**hr, "mandatory_referral": True},
        final,
    ]


@pytest.mark.asyncio
async def test_request_card_is_scoped_to_employee_site(monkeypatch):
    sites = {1: Obj(policy={"hr": [9]}), 2: Obj(policy={})}
    monkeypatch.setattr(c, "scope", AsyncMock(return_value=True))
    monkeypatch.setattr(
        c, "locked_policy", AsyncMock(side_effect=lambda db, sid: sites[sid])
    )
    monkeypatch.setattr(c, "available", AsyncMock(return_value=[9]))
    monkeypatch.setattr(c, "identity", AsyncMock(return_value={}))
    monkeypatch.setattr(
        c, "employee", AsyncMock(side_effect=lambda db, u, eid: Obj(site_id=u.site_id))
    )
    db = Obj(
        get=AsyncMock(side_effect=lambda model, sid: sites[sid]), commit=AsyncMock()
    )
    await c.save(
        1,
        c.Settings(
            hr=[9],
            request_title="  گواهی کارخانه  ",
            request_guide="ساعت دریافت\nاز هشت تا ده",
        ),
        db,
        None,
    )
    await c.save_messages(1, {"issued_body": "گواهی {name}"}, db, None)
    await c.save(1, c.Settings(hr=[9]), db, None)
    first = await c.profile(db, Obj(site_id=1))
    other = await c.profile(db, Obj(site_id=2))
    assert first["request_title"] == "گواهی کارخانه"
    assert first["request_guide"] == "ساعت دریافت\nاز هشت تا ده"
    assert other["request_title"] == c.Settings().request_title
    assert other["request_guide"] == c.Settings().request_guide
    assert sites[1].policy["messages"]["issued_body"] == "گواهی {name}"


@pytest.mark.parametrize(
    "data",
    [
        {"request_title": "  "},
        {"request_guide": "\n "},
        {"request_title": "a" * 121},
        {"request_guide": "a" * 1001},
        {"request_title": "a\nb"},
    ],
)
def test_request_card_limits(data):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        c.Settings(**data)


def test_worklist_filters():
    assert c.work_day("1405/01/01").isoformat() == "2026-03-21T00:00:00+03:30"
    assert c.work_day("1405/01/01", True).day == 22
    with pytest.raises(HTTPException):
        c.work_day("1405/13/33")
    assert [
        c.task_group(k)
        for k in ("manager", "unit", "issueHQ", "receive", "delivery", "voidReview")
    ] == ["approval", "approval", "issue", "receive", "delivery", "void"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stage,version,status",
    [
        ("unit", 0, 409),
        ("issue", 1, 403),
        ("delivery", 1, 403),
        ("receive", 1, 403),
        ("voidReview", 1, 403),
        ("manager", 1, 200),
    ],
)
async def test_batch_scope_and_atomicity(monkeypatch, stage, version, status):
    rows = [
        Obj(id=i, employee_id=12, state="pending", history=[{}], route=[dict(key=k)])
        for i, k in enumerate(("unit", stage), 1)
    ]
    db = AsyncMock()
    db.scalars.return_value = rows
    action = AsyncMock()
    monkeypatch.setattr(c, "perform_action", action)
    u = Obj(employee_id=3)
    payload = c.BatchApproval(
        items=[dict(id=1, version=1), dict(id=2, version=version)]
    )
    if status == 200:
        assert (await c.batch_approve(payload, db, u))["approved"] == 2
        assert action.await_count == 2 and all(
            call.kwargs["commit"] is False for call in action.await_args_list
        )
        db.commit.assert_awaited_once()
        db.reset_mock()
        action.side_effect = [None, HTTPException(409)]
        with pytest.raises(HTTPException):
            await c.batch_approve(payload, db, u)
    else:
        with pytest.raises(HTTPException) as exc:
            await c.batch_approve(payload, db, u)
        assert exc.value.status_code == status
        action.assert_not_awaited()
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_batch_duplicate_own_or_missing():
    db = AsyncMock()
    u = Obj(employee_id=4)
    ref = dict(id=1, version=1)
    with pytest.raises(HTTPException) as err:
        await c.batch_approve(c.BatchApproval(items=[ref, ref]), db, u)
    assert err.value.status_code == 400
    for rows, status in [
        ([], 409),
        ([Obj(id=1, state="pending", route=[dict(key="manager")], employee_id=4)], 403),
    ]:
        db.scalars.return_value = rows
        with pytest.raises(HTTPException) as err:
            await c.batch_approve(c.BatchApproval(items=[ref]), db, u)
        assert err.value.status_code == status
    db.commit.assert_not_awaited()
