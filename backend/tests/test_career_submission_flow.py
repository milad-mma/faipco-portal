import asyncio
import json
import pytest

pytest.importorskip("aiosqlite")
from fastapi import FastAPI, Request
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from httpx import ASGITransport, AsyncClient
from app.api.v1.endpoints import careers as c
from app.models.user import User, Permission, UserPermission
from app.models.site import Site
from app.models.push_dispatch import PushDispatchJob
from app.db.session import Base, get_db


@pytest.mark.asyncio
async def test_recruitment_flow(tmp_path, monkeypatch):
    monkeypatch.setattr(c, "RESUME_DIR", tmp_path / "resumes")
    eng = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "careers.sqlite"))

    @event.listens_for(eng.sync_engine, "connect")
    def sqlite(conn, _):
        conn.create_function("pg_advisory_xact_lock", 1, lambda n: 1)
        conn.create_function("hashtext", 1, hash)

    tables = [
        "sites",
        "users",
        "permissions",
        "user_permissions",
        "roles",
        "role_permissions",
        "user_roles",
        "career_openings",
        "career_forms",
        "career_applications",
        "career_page_settings",
        "push_dispatch_jobs",
    ]
    async with eng.begin() as conn:
        await conn.run_sync(
            lambda db: Base.metadata.create_all(
                db, tables=[Base.metadata.tables[n] for n in tables]
            )
        )
    sessions = async_sessionmaker(eng, expire_on_commit=False)
    async with sessions() as db:
        for n in (1, 2):
            db.add(Site(id=n, name=f"site{n}", code=str(n)))
        db.add(Permission(id=1, code="careers.manage"))
        for n in (1, 2, 3, 4):
            db.add(
                User(id=n, username=str(n), password_hash="test", is_superuser=n == 4)
            )
            if n != 4:
                db.add(
                    UserPermission(
                        user_id=n, permission_id=1, site_id=1 if n != 2 else 2
                    )
                )
        await db.commit()

    async def get_session():
        async with sessions() as db:
            yield db

    async def get_user(request: Request):
        async with sessions() as db:
            return await db.get(User, int(request.headers.get("x-test-user", "1")))

    app = FastAPI()
    app.include_router(c.router, prefix="/careers")
    app.dependency_overrides[get_db] = get_session
    app.dependency_overrides[c.get_current_user] = get_user
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://localhost/careers/"
    ) as client:

        async def req(method, path, user=1, body=None, expect=200, **kwargs):
            r = await client.request(
                method, path, headers={"x-test-user": str(user)}, json=body, **kwargs
            )
            assert r.status_code == expect, (method, path, r.status_code, r.text)
            return r.json()

        page = await req("GET", "page")
        assert not page["openings"] and len(page["general_forms"]) == 1
        general = dict(
            versions=["0:1"],
            answers={"0": {"name": "آزمایشی", "mobile": "۰۹۱۲۳۴۵۶۷۸۹"}},
            consent=True,
        )
        await req("POST", "apply", body=general, expect=201)
        f = await req(
            "POST",
            "forms",
            body=dict(
                publish=True,
                definition={
                    "title": "مهارت",
                    "fields": [
                        {
                            "key": "skill",
                            "label": "مهارت",
                            "type": "text",
                            "required": True,
                            "minimum": 2,
                        }
                    ],
                },
            ),
        )
        form_id = f["id"]
        ws = await req("GET", "workspace", 2)
        assert ws["forms"][0]["draft"] is None
        opening = dict(
            title="کارشناس تست",
            description="توضیحات",
            starts="1400/01/01",
            ends="1490/01/01",
            state="published",
            site_id=1,
            form_ids=[0, form_id],
        )
        await req("POST", "openings", 2, opening, 403)
        oid = (await req("POST", "openings", body=opening))["id"]
        public_opening = (await req("GET", "page"))["openings"][0]
        assert public_opening["description_html"] is None
        assert public_opening["description"] == opening["description"]
        await req("POST", "openings", body={
            **opening, "id": oid, "edit_version": 1, "description_html": "<p><br></p>"
        }, expect=422)
        await req("POST", "openings", body={
            **opening, "id": oid, "edit_version": 1,
            "description_html": "<p>شرایط</p><ul><li>تجربه</li></ul><script>bad()</script>",
        })
        formatted = (await req("GET", "page"))["openings"][0]
        assert formatted["description_html"] == "<p>شرایط</p><ul><li>تجربه</li></ul>"
        assert formatted["description"] == "شرایط تجربه"
        data = {
            **general,
            "opening_id": oid,
            "versions": ["0:1", f"{form_id}:1"],
            "answers": {**general["answers"], str(form_id): {"skill": "آزمون"}},
        }
        pdf = b"%PDF-1.4\n1 0 obj <<>> endobj\n%%EOF"
        submitted = await client.post(
            "apply-with-resume",
            data={"data": json.dumps(data)},
            files={"0.resume": ("resume.pdf", pdf, "application/pdf")},
        )
        assert submitted.status_code == 201, submitted.text
        download = await client.get("applications/2/resume", params={"field": "0.resume"})
        assert download.status_code == 200 and download.content == pdf
        for user in (2, 3):
            assert (await req("GET", "applications", user))["total"] == 1
            for path in ["applications/2", "applications/2/resume"]:
                await req("GET", path, user, expect=404)
            assert (await req("GET", "latest", user))["latest_id"] == 1
        assert (await req("GET", "applications", 1))["total"] == 2
        async with sessions() as db:
            jobs = (
                await db.scalars(select(PushDispatchJob).order_by(PushDispatchJob.id))
            ).all()
            assert jobs[0].user_ids == [1, 2, 3, 4] and jobs[1].user_ids == [1]

        async def claim(u):
            r = await client.post(
                "applications/1/claim", headers={"x-test-user": str(u)}
            )
            return (u, r.status_code)

        claims = await asyncio.gather(claim(2), claim(3))
        assert sorted(status for _, status in claims) == [200, 409], claims
        loser = next(u for u, s in claims if s == 409)
        await req("PUT", "applications/1/review", loser, {"status": "interview"}, 409)
        await req(
            "POST",
            "forms",
            body=dict(
                id=form_id,
                edit_version=1,
                publish=True,
                definition={
                    "title": "ویرایش",
                    "fields": [{"key": "new", "type": "digits", "label": "شناسه"}],
                },
            ),
        )
        assert (await req("GET", "page"))["openings"][0]["forms"][1]["revision"] == 1
        assert (await req("GET", "applications/2"))["details"]["forms"][1][
            "title"
        ] == "مهارت"
        await req(
            "POST",
            "openings",
            4,
            {**opening, "id": oid, "edit_version": 2, "owner_id": 3, "state": "closed"},
        )
        await req("GET", "applications/2", 1, expect=404)
        await req("GET", "applications/2", 3)
        await req("POST", "apply", body=data, expect=409)
        await req(
            "POST",
            "apply",
            body={
                **general,
                "answers": {"0": {"name": "متقاضی دوم", "mobile": "09123456780"}},
            },
            expect=201,
        )
    await eng.dispose()
