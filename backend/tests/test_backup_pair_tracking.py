from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services import backup_archive as archive, backup_retry_queue as queue, backup_settings_service as service


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["ok", "permanent", "older", "corrupt", "moved", "missing", "both"])
async def test_delivery_is_per_pair(tmp_path, monkeypatch, case):
    monkeypatch.setattr(archive, "BACKUP_DIR", tmp_path)
    stem = "faipco-backup-20261226-101010-" + "a" * 32
    database, storage = [tmp_path / f"{stem}-{kind}.zip" for kind in ("database", "storage")]
    for path in (database, storage):
        path.write_bytes(path.name.encode())
    settings = SimpleNamespace(archive_password_encrypted=None, local_enabled=True, local_path="A")
    db = AsyncMock()
    monkeypatch.setattr(service.BackupSettingsService, "get_settings", AsyncMock(return_value=settings))
    monkeypatch.setattr(service, "enabled_kinds", lambda s: ["local", "email"])
    monkeypatch.setattr(archive, "build_archive", AsyncMock(return_value=dict(
        filename=database.name, path=database, storage_path=storage, manifest={})))
    monkeypatch.setattr(archive, "remove_old_local", lambda keep: None)
    delivery = AsyncMock(side_effect=[
        OSError("timeout"), "ok", OSError("timeout") if case == "both" else "ok",
        service.PermanentDeliveryError("too large") if case == "permanent" else "ok",
    ])
    monkeypatch.setattr(service, "deliver_to", delivery)
    assert not (await service.run_scheduled_backup(db))["ok"]
    assert settings.last_run_success is False
    retry = AsyncMock(return_value="ok")
    monkeypatch.setattr(service, "deliver_to", retry)
    if case == "older":
        settings.last_run_at += timedelta(days=1)
    if case == "corrupt":
        (queue.pending_dir() / database.name).write_bytes(b"damaged")
    if case == "moved":
        settings.local_path = "B"
    if case == "missing":
        queue._record_path(database.name).unlink()
    await queue.retry_due(db, force=True)
    assert settings.last_run_success is (case in ("ok", "both"))
    if case in ("corrupt", "moved"):
        retry.assert_not_called()
    if case != "missing":
        pair = queue._read(queue._record_path(database.name))
        assert pair["restore"] == "untested"
        assert len(pair["members"]) == 2


def test_bad_queue_metadata_is_visible(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "BACKUP_DIR", tmp_path)
    meta = queue.pending_dir() / "bad.json"
    meta.write_text("{")
    with pytest.raises(ValueError):
        queue.list_entries(strict=True)
    assert meta.exists()


@pytest.mark.asyncio
async def test_stale_discard_is_rejected(monkeypatch):
    from app.api.v1.endpoints import backup
    from app.core import scheduler
    from fastapi import HTTPException
    from unittest.mock import Mock
    item = {"filename": "test", "kinds": {"local": {"attempts": 2}}}
    discard = Mock(return_value=True)
    unlock = AsyncMock()
    monkeypatch.setattr(scheduler, "_try_advisory_lock", AsyncMock(return_value=True))
    monkeypatch.setattr(scheduler, "_advisory_unlock", unlock)
    monkeypatch.setattr(queue, "list_entries", lambda **kw: [item])
    monkeypatch.setattr(queue, "discard", discard)
    with pytest.raises(HTTPException) as exc:
        await backup.discard_retry_item("test", "old", None, None)
    assert exc.value.status_code == 409
    discard.assert_not_called()
    await backup.discard_retry_item("test", queue.entry_version(item), None, None)
    discard.assert_called_once_with("test")
    assert unlock.await_count == 2
