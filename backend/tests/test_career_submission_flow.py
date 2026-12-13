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
from app.models.employee import Employee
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
        "career_opening_reviewers",
        "employees",
        "career_forms",
        "career_applications",
        "career_page_settings",
        "push_dispatch_jobs",
        "system_settings",
    ]
    async with eng.begin() as conn:
        await conn.run_sync(
            lambda db: Base.metadata.create_all(
                db, tables=[Base.metadata.tables[n] for n in tables]
            )
        )
    sessions = async_sessionmaker(eng, expire_on_commit=False)
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", sessions)
    async with sessions() as db:
        for n in (1, 2):
            db.add(Site(id=n, name=f"site{n}", code=str(n)))
        db.add(Permission(id=1, code="careers.manage"))
        db.add(Employee(id=30, site_id=1, first_name="کارشناس", last_name="آزمایشی", personnel_code="0030"))
        for n in (1, 2, 3, 4):
            db.add(
                User(id=n, username=str(n), password_hash="test", employee_id=30 if n == 3 else None, is_superuser=n == 4)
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

        await req("GET", "notification-templates", 1, expect=403)
        await req("PUT", "notification-templates?site_id=2", 1, {"texts": {}}, expect=403)
        await req("PUT", "notification-templates?site_id=1", 1, {"texts": {"careers.submitted":"{position} / {case_id}"}})
        page = await req("GET", "page")
        assert not page["openings"] and not page["general_forms"]
        await req("POST", "apply", body={"versions": ["0:1"], "answers": {}, "consent": True}, expect=409)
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
                        },
                        {"key": "identifier", "label": "کد ملی", "type": "digits", "role": "mobile"},
                        {"key": "code", "label": "شماره پرونده", "type": "number",
                         "min_digits": 5, "max_digits": 5, "keep_leading_zeros": True},
                        {"key": "resume", "label": "رزومه", "type": "pdf"}
                    ],
                },
            ),
        )
        form_id = f["id"]
        assert (await req("GET", "page"))["general_forms"][0]["id"] == form_id
        general = dict(versions=[f"{form_id}:1"], answers={str(form_id): {"skill": "آزمون"}}, consent=True)
        await req("POST", "apply", body=general, expect=201)
        ws = await req("GET", "workspace", 2)
        assert ws["forms"][0]["draft"] is None
        opening = dict(
            title="کارشناس تست",
            description="توضیحات",
            starts="1400/01/01",
            ends="1490/01/01",
            state="published",
            site_id=1,
            form_ids=[form_id],
            reviewer_ids=[1, 3],
        )
        await req("POST", "openings", 2, opening, 403)
        await req("POST", "openings", body={**opening, "form_ids":[0, form_id]}, expect=422)
        await req("POST", "openings", body={**opening, "reviewer_ids":[1,2]}, expect=422)
        oid = (await req("POST", "openings", body=opening))["id"]
        reviewers = await req("GET", "reviewers/1")
        person = next(r for r in reviewers if r["id"] == 3)
        assert person["name"] == "کارشناس آزمایشی" and person["personnel_code"] == "0030"
        await req("GET", "reviewers/1", 2, expect=403)
        shared = (await req("GET", "workspace", 3))["openings"][0]
        assert person in shared["reviewers"]
        await req("PUT", "general-forms", 4, {"form_ids": [0, form_id]}, expect=422)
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
            "versions": [f"{form_id}:1"],
            "answers": {str(form_id): {"skill": "آزمون", "identifier": "۰۰۱۲۳۴۵۶۷۸", "code": "۰۰۱۲۳"}},
        }
        pdf = b"%PDF-1.4\n1 0 obj <<>> endobj\n%%EOF"
        submitted = await client.post(
            "apply-with-resume",
            data={"data": json.dumps(data)},
            files={f"{form_id}.resume": ("resume.pdf", pdf, "application/pdf")},
        )
        assert submitted.status_code == 201, submitted.text
        saved = await req("GET", "applications/2")
        assert saved["details"]["answers"][str(form_id)]["code"] == "00123"
        assert saved["details"]["answers"][str(form_id)]["identifier"] == "0012345678"
        download = await client.get("applications/2/resume", params={"field": f"{form_id}.resume"})
        assert download.status_code == 200 and download.content == pdf
        assert (await req("GET", "applications", 3))["total"] == 2
        assert (await req("GET", "latest", 3))["latest_id"] == 2
        assert (await req("GET", "latest?after=1", 3))["message"] == "کارشناس تست / 2"
        for user in (2,):
            assert (await req("GET", "applications", user))["total"] == 1
            for path in ["applications/2", "applications/2/resume"]:
                await req("GET", path, user, expect=404)
            assert (await req("GET", "latest", user))["latest_id"] == 1
        assert (await req("GET", "applications", 1))["total"] == 2
        async with sessions() as db:
            jobs = (
                await db.scalars(select(PushDispatchJob).order_by(PushDispatchJob.id))
            ).all()
            assert "همکاری عمومی" in jobs[0].body and jobs[1].body == "کارشناس تست / 2"
            assert jobs[0].user_ids == [1, 2, 3, 4] and set(jobs[1].user_ids) == {1, 3}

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
        assert (await req("GET", "page"))["openings"][0]["forms"][0]["revision"] == 1
        assert (await req("GET", "applications/2"))["details"]["forms"][0][
            "title"
        ] == "مهارت"
        await req(
            "POST",
            "openings",
            4,
            {**opening, "id": oid, "edit_version": 2, "owner_id": 3, "reviewer_ids":[3], "state": "closed"},
        )
        await req("GET", "applications/2", 1, expect=404)
        await req("GET", "applications/2", 3)
        await req("POST", "apply", body=data, expect=409)
        await req(
            "POST",
            "apply",
            body={
                **general,
                "versions": [f"{form_id}:2"],
                "answers": {str(form_id): {"new": "123"}},
            },
            expect=201,
        )
        await req("DELETE", "applications/2", 1, expect=404)
        await req("DELETE", "applications/3", 1, expect=403)
        await req("DELETE", "applications/2", 3)
        assert not list(c.RESUME_DIR.glob("*.pdf"))
        await req("GET", "applications/2", 3, expect=404)
        await req("DELETE", "applications/3", 4)
    await eng.dispose()
