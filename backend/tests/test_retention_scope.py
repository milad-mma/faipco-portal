from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.core.backup_schedule_logic import is_backup_due
from app.services import backup_archive as archive, backup_destinations as dest, backup_retry_queue as queue
from app.services import backup_settings_service as service, remote_backup_service as remote


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "BACKUP_DIR", tmp_path / "source")
    archive.backup_dir()
    monkeypatch.setattr(dest.R, "check_local_path", str)
    target = tmp_path / "shared"
    target.mkdir()
    return SimpleNamespace(local_enabled=True, local_path=str(target), retention_count=1, retention_days=1,
                           retention_mode=SimpleNamespace(value="count"), verify_full=True), target


def record(settings, folder, day, state="delivered"):
    stamp = datetime(2020, 1, day, tzinfo=timezone.utc)
    paths = [folder / f"faipco-backup-{stamp:%Y%m%d-%H%M%S}-{'a'*32}-{k}.zip" for k in ("database", "storage")]
    for path in paths:
        path.write_bytes(path.name.encode())
    pair = queue.begin_pair(paths, {p.name: dest.R.sha256_file(p) for p in paths}, stamp, settings, ["local"])
    for member in pair["members"].values():
        member["delivery"]["local"] = state
    queue.save_pair(pair)
    return pair


@pytest.mark.parametrize("mode", ["count", "days"])
def test_shared_destination(local, mode):
    settings, folder = local
    settings.retention_mode.value = mode
    old = record(settings, folder, 1)
    for day, key in [(2, "owner"), (3, "destinations")]:
        foreign = record(settings, folder, day)
        foreign[key] = "foreign" if key == "owner" else {"local": "other"}
        queue.save_pair(foreign)
    record(settings, folder, 4, "failed")
    partial = record(settings, folder, 5)
    (folder / partial["database"]).unlink()
    current = record(settings, folder, 6)
    (folder / "faipco-backup-20000101-000000.zip").write_bytes(b"legacy")
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    scope = queue.retention_scope(settings, "local", current)
    def preview(names, db):
        return remote._files_to_delete_for_retention(names, eligible=scope, current=db, mode=mode,
                                                     retention_count=1, retention_days=1)
    assert not preview(set(before) - {current["database"]}, current["database"])
    assert not preview(before, old["database"])
    assert set(preview(before, current["database"])) == set(old["members"])
    assert len(list(folder.iterdir())) == len(before)
    assert service._prune_verified(settings, "local", current) == 2
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == {
        n: data for n, data in before.items() if n not in old["members"]}


def test_source_and_disk(local, monkeypatch):
    settings, folder = local
    alias = folder / "alias"
    alias.symlink_to(archive.BACKUP_DIR)
    with pytest.raises(remote.RemoteBackupError):
        dest._local_dir(str(alias), create=True)
    source = archive.BACKUP_DIR / "source.zip"
    source.write_bytes(b"zip")
    monkeypatch.setattr(dest.shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
    with pytest.raises(remote.RemoteBackupError, match="فضای"):
        service._deliver_sync(settings, "local", source, source.name, "a"*64)
    assert source.read_bytes() == b"zip" and not (folder / source.name).exists()


@pytest.mark.asyncio
async def test_stale_retry_and_destination_change(local, monkeypatch):
    settings, folder = local
    old = record(settings, archive.BACKUP_DIR, 1, "retry")
    new = record(settings, folder, 2)
    settings.last_run_at = datetime.fromisoformat(new["created_at"])
    settings.last_run_success = True
    name = old["database"]
    queue.enqueue(archive.BACKUP_DIR / name, name, old["members"][name]["sha256"],
                  datetime.fromisoformat(old["created_at"]), {"local": "timeout"})
    monkeypatch.setattr(service.BackupSettingsService, "get_settings", AsyncMock(return_value=settings))
    prune = Mock()
    monkeypatch.setattr(dest, "retention_local", prune)
    settings.local_path += "/other"
    changed = record(settings, folder, 3)
    queue.note_success("local", datetime.fromisoformat(changed["created_at"]), pair=changed)
    assert queue.list_entries()
    settings.local_path = str(folder)
    await queue.retry_due(AsyncMock(), force=True)
    assert not queue.list_entries() and (folder / name).exists()
    assert settings.last_run_success and all((folder / f).exists() for f in new["members"])
    prune.assert_not_called()


@pytest.mark.parametrize("kind", ["daily", "weekly", "interval"])
def test_catch_up_once(kind):
    now = datetime(2026, 12, 26, 10, 5, tzinfo=timezone.utc)
    args = dict(schedule_type=kind, schedule_hour=2, schedule_minute=30, schedule_weekday=1,
                schedule_interval_hours=6, now_utc=now)
    old = now - timedelta(days=30)
    assert is_backup_due(**args, schedule_enabled=True, last_run_at=old)
    assert not is_backup_due(**args, schedule_enabled=True, last_run_at=now - timedelta(minutes=1))
    assert not is_backup_due(**args, schedule_enabled=False, last_run_at=old)


@pytest.mark.parametrize("kind", ["ftp", "sftp", "smb", "s3"])
def test_remote_adapters_preview_and_apply(kind, local, monkeypatch):
    settings, folder = local
    old, new = [record(settings, folder, day) for day in (1, 2)]
    scope = queue.retention_scope(settings, "local", new)
    filenames = [p.name for p in folder.iterdir()]
    names = filenames + ["faipco-backup-20000101-000000.zip", filenames[0] + ".part"]
    opts = dict(eligible=scope, current=new["database"], mode="count", retention_count=1, retention_days=1)
    auth = dict(host="test", username="fake", password="", path="test")
    removed = []
    if kind == "smb":
        def fake(target, auth, command, *, directory):
            assert directory == "test"
            if command == "ls":
                return "\n".join(f"  {n}  A  20  Fri" for n in names)
            removed.append(command.split('"')[1])
            return ""
        monkeypatch.setattr(remote, "_run_smbclient", fake)
        result = remote.apply_smb_retention(**auth, share="share", domain=None, **opts)
    elif kind == "ftp":
        client = Mock()
        client.nlst.return_value = names
        client.delete.side_effect = removed.append
        monkeypatch.setattr(remote, "_connect_ftp", lambda *a, **k: client)
        result = remote.apply_ftp_retention(**auth, port=21, use_tls=True, **opts)
    elif kind == "sftp":
        client = Mock()
        client.listdir.return_value = names
        client.remove.side_effect = removed.append
        monkeypatch.setattr(dest, "_sftp_connect", lambda *a, **k: (Mock(), client, None))
        result = dest.retention_sftp(**auth, port=22, host_key="", **opts)
    else:
        def request(method, key):
            assert method == "DELETE" and key.startswith("test/")
            removed.append(key[5:])
            return SimpleNamespace(status_code=204)
        monkeypatch.setattr(dest, "_S3", lambda **k: SimpleNamespace(request=request))
        monkeypatch.setattr(dest, "_s3_list", lambda *a: ["test/" + n for n in names])
        result = dest.retention_s3(endpoint="", region="", bucket="", prefix="test", access_key="",
                                   secret_key="", path_style=True, **opts)
    assert result == 2 and set(removed) == set(old["members"])


def test_matching_pair_supersedes_older_queue_only(local):
    settings, folder = local
    old = record(settings, archive.BACKUP_DIR, 1, "retry")
    new = record(settings, folder, 2)
    name = old["database"]
    queue.enqueue(archive.BACKUP_DIR / name, name, old["members"][name]["sha256"],
                  datetime.fromisoformat(old["created_at"]), {"local": "timeout"})
    assert queue.list_entries()
    queue.note_success("local", datetime.fromisoformat(new["created_at"]), pair=new)
    assert not queue.list_entries()
