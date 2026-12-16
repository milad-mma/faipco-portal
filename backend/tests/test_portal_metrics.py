import asyncio
from collections import deque
from types import SimpleNamespace

import pytest

from app.services import portal_metrics as m


def test_window_merges_completed_buckets(monkeypatch):
    monkeypatch.setattr(m, "buckets", deque(maxlen=13))
    monkeypatch.setattr(m.time, "time", lambda: 47)
    m.request(.02, 200)
    m.request(.4, 500)
    w = dict(started=0, buckets=list(m.buckets), queries=[], backup=None)
    assert m.summarize([w], 49)["count"] == 0
    data = m.summarize([w, w], 60)
    assert (data["count"], data["failed"], data["avg"], data["p95"]) == (4, 2, 210, 400)
    assert m.summarize([w], 110)["avg"] is None


def test_sql_redaction(monkeypatch):
    monkeypatch.setattr(m, "queries", deque(maxlen=60))
    context = SimpleNamespace(faipco_timer=m.time.perf_counter() - .2)
    m.after_sql(None, None, "SELECT 'private' FROM secret_table", ["sensitive"], context, False)
    q = m.queries[-1]
    assert q["op"] == "SELECT" and q["table"] is None
    assert all(v not in str(q) for v in ("private", "secret_table", "sensitive"))


@pytest.mark.parametrize("fail", [False, True])
def test_delivery_in_thread(monkeypatch, fail):
    monkeypatch.setattr(m, "backup", None)

    def send():
        m.record_size(100)
        with m.timed_step("upload"):
            pass
        with m.timed_step("verify"):
            if fail:
                raise IOError("failed")

    @m.observe_backup
    async def run():
        with m.building():
            pass
        with m.delivery("sftp", "storage"):
            await asyncio.to_thread(send)
        return {"ok": True, "filename": "sample.zip"}

    if fail:
        with pytest.raises(IOError):
            asyncio.run(run())
    else:
        assert asyncio.run(run())["ok"]
    row, = m.backup["parts"]
    assert row["size"] == 100 and row["upload"] >= 0 and row["verify"] >= 0
    assert row["state"] == m.backup["state"] == ("failed" if fail else "ok")
    assert "phase" not in row and m.backup["build"] >= 0
