import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, text
from starlette.requests import Request

from app.api.v1.endpoints import portal_mcp
from app.services import mcp_diagnostics as reports
from app.models.advance import AdvanceRequest
from app.models.loan import LoanRequest


@pytest.mark.asyncio
async def test_module_scope_and_window(monkeypatch):
    async def scope(db, viewer, codes):
        return {7} if "loans.view" in codes else set()

    monkeypatch.setattr(reports.tracking, "report_sites", scope)
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        for model in (LoanRequest, AdvanceRequest):
            table = model.__tablename__
            conn.execute(text(f"CREATE TABLE {table} (site_id INTEGER, status TEXT, created_at TIMESTAMP)"))
            now = datetime.now(timezone.utc)
            for site, days in ((7, 0), (7, 2), (8, 0)):
                conn.execute(text(f"INSERT INTO {table} VALUES (:site, 'review', :at)"),
                             {"site": site, "at": (now - timedelta(days=days, minutes=5)).replace(tzinfo=None)})
        db = SimpleNamespace(execute=AsyncMock(side_effect=conn.execute))
        result = await reports.management_summary(db, object(), reports.ManagementWindow())
        assert result["current_status_of_requests_created_in_window"] == {"loans": {"review": 1}}
        result = await reports.management_summary(db, object(), reports.ManagementWindow(site_id=8))
        assert result["current_status_of_requests_created_in_window"] == {}


@pytest.mark.asyncio
async def test_rpc_discovery_and_call_share_permissions(monkeypatch):
    monkeypatch.setattr(portal_mcp, "allowed_tools", AsyncMock(return_value={"management_summary"}))
    monkeypatch.setattr(portal_mcp, "get_settings", lambda: SimpleNamespace(FRONTEND_URL="https://example.test"))

    async def rpc(method, params, viewer):
        body = json.dumps(dict(jsonrpc="2.0", id=1, method=method, params=params)).encode()
        request = Request({"type": "http", "headers": [(b"content-type", b"application/json")]},
                          AsyncMock(return_value={"type": "http.request", "body": body}))
        return json.loads((await portal_mcp.handle_rpc(request, object(), viewer)).body)

    public = await rpc("tools/list", {}, None)
    assert [t["name"] for t in public["result"]["tools"]] == ["get_portal_version"]
    manager = await rpc("tools/list", {}, object())
    assert {t["name"] for t in manager["result"]["tools"]} == {"management_summary", "get_portal_version"}
    assert "error" in await rpc("tools/call", {"name": "error_summary"}, object())
    assert "error" in await rpc("tools/call", {"name": "management_summary", "arguments": {"hours": 169}}, object())
