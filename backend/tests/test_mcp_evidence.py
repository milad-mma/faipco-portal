from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from app.services import mcp_evidence as ev

ADMIN = SimpleNamespace(is_superuser=True)


@pytest.mark.asyncio
async def test_entitlement_and_field_boundary():
    with pytest.raises(HTTPException):
        await ev.catalog(None, SimpleNamespace(is_superuser=False), ev.Catalog())
    all_tables = await ev.catalog(None, ADMIN, ev.Catalog())
    assert "backup_runs" in all_tables["row_datasets"]
    assert not ev.ROW_TABLES.difference(ev.Base.metadata.tables)
    assert "mcp_diagnostic_grants" in all_tables["count_only"]
    for table, forbidden in [("users", "password_hash"), ("employees", "national_code"),
                             ("push_subscriptions", "endpoint"), ("user_sessions", "sid")]:
        schema = await ev.catalog(None, ADMIN, ev.Catalog(dataset=table))
        assert forbidden not in schema["fields"]
    for args in [dict(dataset="mcp_diagnostic_grants"),dict(dataset="employees",equals={"national_code":"123"}),
                 dict(dataset="users",equals={"id":"2 or 1=1"})]:
        assert "error" in await ev.records(None, ADMIN, ev.Records(**args))


@pytest.mark.asyncio
async def test_filtered_counts_and_page():
    engine = create_engine("sqlite://")
    table = ev.table_for("notice_reads")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE notice_reads(id INTEGER, notice_id INTEGER,user_id INTEGER,read_at TIMESTAMP)"))
        conn.execute(text("INSERT INTO notice_reads VALUES(1,3,40,NULL),(2,3,41,NULL),(3,4,40,NULL)"))
        db = SimpleNamespace(execute=AsyncMock(side_effect=conn.execute),get_bind=lambda:engine)
        page = await ev.records(db,ADMIN,ev.Records(dataset=table.name,equals={"notice_id":3},limit=1))
        assert page["rows"][0]["id"] == 2 and page["next_offset"] == 1
        counts = await ev.records(db,ADMIN,ev.Records(dataset=table.name,mode="count",group_by="notice_id"))
        assert counts["rows"] == [{"notice_id":3,"count":2},{"notice_id":4,"count":1}]


@pytest.mark.asyncio
async def test_trace_filters_out_log_values():
    error = SimpleNamespace(id=4,last_seen=None,detail='File "/var/www/backend/app/services/test.py", line 29, in check\npassword=hidden')
    result = await ev.error_frames(SimpleNamespace(get=AsyncMock(return_value=error)), ADMIN, ev.Frames(error_group_id=4))
    assert result["frames"] == [{"file":"app/services/test.py","line":29,"function":"check"}]
    assert "hidden" not in str(result)


@pytest.mark.asyncio
async def test_notice_case_matches_person_site_and_dispatch_origin(monkeypatch):
    monkeypatch.setattr(ev, "dispatch_origin", lambda: "test")
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        for ddl in (
            "employees(id INTEGER, site_id INTEGER, personnel_code TEXT, is_active BOOLEAN, is_enabled BOOLEAN)",
            "users(id INTEGER, employee_id INTEGER, is_active BOOLEAN)",
            "push_dispatch_jobs(id INTEGER, origin TEXT, notice_id INTEGER,status TEXT, created_at TIMESTAMP, no_device_count INTEGER)",
            "push_dispatch_deliveries(id INTEGER, job_id INTEGER, user_id INTEGER, subscription_id INTEGER, session_id INTEGER, status TEXT, attempts INTEGER, accepted_at TIMESTAMP, received_at TIMESTAMP, opened_at TIMESTAMP)",
            "notice_reads(user_id INTEGER,notice_id INTEGER,read_at TIMESTAMP)",
        ):
            conn.execute(text("CREATE TABLE " + ddl))
        for insert in (
            "employees VALUES(1,11,'007',1,1),(2,22,'007',1,1)",
            "users VALUES(31,1,1),(32,2,1)",
            "push_dispatch_jobs VALUES(4,'test',284,'sent',NULL,0),(5,'other',284,'sent',NULL,0)",
            "push_dispatch_deliveries VALUES(10,4,31,1,1,'accepted',1,NULL,NULL,NULL),(11,4,32,2,2,'accepted',1,NULL,NULL,NULL),(12,5,31,1,1,'accepted',1,NULL,NULL,NULL)",
            "notice_reads VALUES(32,284,'2026-01-01 12:00:00')",
        ):
            conn.execute(text("INSERT INTO " + insert))
        db = SimpleNamespace(execute=AsyncMock(side_effect=conn.execute),scalar=AsyncMock(side_effect=conn.scalar))
        result = await ev.notice_case(db, ADMIN, ev.NoticeCase(site_id=11, personnel_code="007", notice_id=284))
        assert [d["id"] for d in result["employee_deliveries"]] == [10]
        assert [j["id"] for j in result["notice_jobs"]] == [4]
        assert result["notice_read_at"] is None


@pytest.mark.asyncio
async def test_letter_counts_respect_revocation():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE oa_letters(id INTEGER)"))
        conn.execute(text("CREATE TABLE oa_letter_access(letter_id INTEGER, employee_id INTEGER, revoked_at TIMESTAMP)"))
        conn.execute(text("INSERT INTO oa_letters VALUES(1),(2),(3)"))
        conn.execute(text("INSERT INTO oa_letter_access VALUES(1,7,NULL),(2,7,'2026-01-01'),(3,8,NULL)"))
        db = SimpleNamespace(get_bind=lambda:engine,execute=AsyncMock(side_effect=conn.execute))
        result = await ev.records(db,SimpleNamespace(is_superuser=True,employee_id=7),
                                  ev.Records(dataset="oa_letters",mode="count"))
        assert result["rows"] == [{"count":1}]
