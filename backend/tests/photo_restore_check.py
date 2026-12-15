"""Destructive fixture only for an empty disposable local faipco_photos_test DB."""
import asyncio
import os
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.db.session import engine, AsyncSessionLocal
from app.services import file_store as fs, photo_recovery, storage_migration
from app.sync_engine.sync_service import SyncService


async def main():
    url = make_url(os.environ["DATABASE_URL"])
    assert url.database == "faipco_photos_test" and url.host == "127.0.0.1" and not url.query
    assert url == make_url(get_settings().DATABASE_URL)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "storage"
        before = Path(tmp) / "storage-before-restore"
        get_settings().STORAGE_DIR = str(root)
        rows = [{"code":str(i), "image": b"\xff\xd8" + str(i).encode()} for i in range(1,76)]
        mapping = SimpleNamespace(photo_table="src",photo_emp_no_column="code",photo_thumbnail_column="image")
        adapter = SimpleNamespace(fetch_rows=AsyncMock(return_value=rows))
        async with AsyncSessionLocal() as db:
            assert not await db.scalar(text("SELECT count(*) FROM sites"))
            await db.execute(text("INSERT INTO sites(id,code,name) VALUES(1,'abc','test')"))
            initial = []
            for row in rows:
                ref = fs.put("employees","photo-"+row["code"],row["image"],folder=fs.owner(row["code"],1))
                initial.append(ref)
                await db.execute(text("""INSERT INTO employees(site_id,personnel_code,first_name,last_name,
                    file_ref,photo_thumbnail) VALUES(1,:code,'x','y',:ref,:legacy)"""),
                    dict(code=row["code"],ref=ref,legacy=row["image"] if row["code"]!="1" else None))
            await db.commit()
            root.rename(before)
            for _ in range(2):
                await SyncService(db)._sync_employee_photos(1, adapter, mapping)
                await db.commit()
            refs = set((await db.execute(text("SELECT file_ref FROM employees"))).scalars())
            assert refs == set(initial)
            report = await storage_migration.audit(db)
            assert report["legacy"] == 74 and report["groups"]["employees"]["missing"] == 0
            assert not await db.scalar(text("SELECT count(*) FROM storage_releases"))
            print("75 missing photos, two sync runs: paths unchanged, legacy 74, no deletion queued")
            for row in rows:
                ref = fs.put("employees","photo",row["image"],folder=fs.owner(row["code"],1))
                await db.execute(text("UPDATE employees SET file_ref=:ref WHERE personnel_code=:code"),
                                 dict(ref=ref,code=row["code"]))
            await db.execute(text("DELETE FROM storage_releases"))
            await db.commit()
            result = await photo_recovery.run(db)
            print(result)
            assert result["matched"] == 75
            await db.rollback()
            assert (await photo_recovery.run(db,75))["moved"] == 75
            await db.commit()
            assert (await storage_migration.audit(db))["groups"]["employees"]["unlinked"] == 0
            assert len(list(before.rglob("*.jpg"))) == 75
            rows[0]["image"] = b"\xff\xd8changed"
            await SyncService(db)._sync_employee_photos(1, adapter, mapping)
            await db.commit()
            assert await db.scalar(text("SELECT count(*) FROM storage_releases")) == 1
            print("Quarantine, original preservation and changed photo passed")
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
