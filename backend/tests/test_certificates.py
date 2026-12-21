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
async def test_flow(monkeypatch):
    monkeypatch.setattr(
        c, "available", AsyncMock(side_effect=lambda db, ids, sid=None: sorted(ids))
    )
    monkeypatch.setattr(
        c, "policy", AsyncMock(return_value=c.Settings(enabled=True, hr=[8, 9]))
    )
    monkeypatch.setattr(c, "enqueue_event_push", AsyncMock())
    monkeypatch.setattr(
        c.LoanService, "resolve_unit_manager", AsyncMock(return_value=None)
    )
    p = c.Settings(
        enabled=True, manager=1, hr=[2, 3], destination=2, deduction="optional"
    )
    e = c.E(id=1, site_id=1)
    route = await c.workflow(None, e, "deduction", p)
    assert [s["key"] for s in route] == ["hr", "issue"]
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
    with pytest.raises(HTTPException):
        await act(3, "issue", 0)
    await act(2, "approve", 0)
    with pytest.raises(HTTPException):
        await act(3, "approve", 0)
    await act(3, "refer", 1)
    assert r.actors == [8, 9]
    await act(8, "issue", 2)
    assert r.serial_no and r.state == "issued"
    await act(9, "deliver", 3)
    assert r.state == "delivered" and not r.actors
    assert c.enqueue_event_push.await_count == 4
    p.deduction = "required"
    assert [s["key"] for s in await c.workflow(None, e, "deduction", p)] == [
        "hr",
        "hq",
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
        dict(role="unit", state="current"),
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
