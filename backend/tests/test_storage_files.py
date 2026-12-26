"""Regression coverage for private paths and paired backup policies."""

from datetime import datetime, timezone
import hashlib
import json
import zipfile

import pytest

from app.core import backup_dest_rules as dest, backup_rules as rules
from app.services import file_store as fs, storage_archive as sa
from app.services.remote_backup_service import _files_to_delete_for_retention


def test_immutable_file_refs(tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "root", lambda: tmp_path)
    folder = fs.owner("00077", 3)
    assert folder == "00077-s3" and fs.owner("00077", 4) != folder
    first = fs.put("family", "document", b"first", "application/pdf", folder)
    second = fs.put("family", "document", b"second", "application/pdf", folder)
    assert fs.read(first) == b"first" and fs.read(second) == b"second"
    assert fs.read(first, module="insurance") is None
    path = fs.safe_path(fs.metadata(first)["key"])
    path.write_bytes(b"wrong")
    assert fs.read(first) is None and fs.read(first, b"first") == b"first"
    assert fs.read(first, b"other") is None
    path.unlink()
    assert fs.read(first) is None
    path.write_bytes(b"first")
    assert fs.read(first) == b"first"
    one = fs.put("employees", "photo", b"one", folder=folder, migration_key="employee/42")
    assert fs.put("employees", "photo", b"one", folder=folder, migration_key="employee/42") == one


def test_safe_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "root", lambda: tmp_path)
    (tmp_path / "notices").symlink_to(tmp_path.parent, target_is_directory=True)
    for key in (
        "family/../escape",
        "/root/test",
        "notices/test",
        "branding//fake",
        "branding/a\\b",
        "../file",
        "automation/quarantine/abc",
    ):
        with pytest.raises(ValueError):
            fs.safe_path(key)


def test_no_publication_on_bad_hash(tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "root", lambda: tmp_path)
    items = [
        dict(key="branding/file" + str(i), size=3, sha256=hashlib.sha256(b"abc").hexdigest()) for i in range(2)
    ]
    archive = tmp_path / "x.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(
            sa.INDEX, json.dumps(dict(format=sa.FORMAT, set_id="a" * 32, database_sha256="b" * 64, items=items))
        )
        z.writestr(items[0]["key"], b"abc")
        z.writestr(items[1]["key"], b"bad")
    with pytest.raises(sa.ArchiveError):
        sa.restore_storage(archive, None)
    assert not (tmp_path / "branding").exists()


def test_retention_counts_pairs():
    def pair(day):
        return [f"faipco-backup-2026120{day}-000000-{'a' * 32}-{kind}.zip" for kind in ("database", "storage")]

    a, b, c = pair(1), pair(2), pair(3)

    def obsolete(names):
        eligible = {db: datetime(2026, 12, day, tzinfo=timezone.utc)
                    for day, (db, storage) in enumerate((a, b, c), 1) if db in names and storage in names}
        return set(_files_to_delete_for_retention(names, mode="count", retention_count=1, retention_days=1,
                                                   eligible=eligible, current=max(eligible)))

    assert not obsolete(a + b[:1])
    assert obsolete(a + b + c[1:]) == set(a)
    assert obsolete(a + b + c) == set(a + b)
    assert all(rules.parse_filename(n) and dest.parse_filename_ok(n) for n in a + b + c)
    entries = [dict(filename=n, created_at=n[:22]) for n in a + b + c]
    assert set(dest.entries_to_drop(entries, keep=2)) == set(a)


@pytest.mark.asyncio
async def test_missing_photo_concurrent_repair(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setattr(fs, "root", lambda: tmp_path)
    ref = fs.put("employees", "request", b"photo", folder="123-s1")
    path = fs.safe_path(fs.metadata(ref)["key"])
    path.unlink()
    states = await asyncio.gather(*(fs.photo_sync_state(ref, None, b"photo") for _ in range(8)))
    assert states.count("repaired") == 1
    assert states.count("unchanged") == 7
    assert list(path.parent.iterdir()) == [path]
    assert path.read_bytes() == b"photo"
    path.write_bytes(b"other content")
    with pytest.raises(ValueError):
        await fs.photo_sync_state(ref, None, b"photo")
    assert path.read_bytes() == b"other content"
