import asyncio
from types import SimpleNamespace
import pytest
from fastapi import HTTPException, Response
from app.core.deps import require_superuser
from app.api.v1.endpoints.dashboard import operations, notice_counts


def test_overview_requires_superuser():
    with pytest.raises(HTTPException) as exc:
        asyncio.run(require_superuser(SimpleNamespace(is_superuser=False)))
    assert exc.value.status_code == 403


def test_overview_empty(monkeypatch):
    class Empty:
        def all(self):
            return []
        def mappings(self):
            return self
        def one(self):
            return dict(errors=0, last_run_at=None, last_run_success=None, schedule_enabled=None)
        async def execute(self, stmt):
            from sqlalchemy.dialects.postgresql import dialect
            stmt.compile(dialect=dialect())
            return self
    response = Response()
    data = asyncio.run(operations(response, Empty(), SimpleNamespace(is_superuser=True)))
    assert data["sites"] == [] and data["last_run_success"] is None
    assert "no-store" in response.headers["cache-control"]
    assert asyncio.run(notice_counts(Empty(), {1, 2})) == ({}, 0)
