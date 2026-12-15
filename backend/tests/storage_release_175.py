"""Run directly against a disposable, empty faipco_release_test migrated to 175."""
import asyncio
import os
import tempfile

import asyncpg
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.services import file_store as fs, storage_release as release


async def main():
    url = make_url(os.environ["DATABASE_URL"])
    assert url.host == "127.0.0.1" and url.database == "faipco_release_test" and not url.query
    assert url == make_url(get_settings().DATABASE_URL)
    dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
    db = await asyncpg.connect(dsn)
    other = await asyncpg.connect(dsn)
    assert not await db.fetchval("SELECT count(*) FROM sites")
    assert not await db.fetchval("SELECT count(*) FROM storage_releases")

    async def empty():
        for _ in range(100):
            if not await db.fetchval("SELECT count(*) FROM storage_releases"):
                return
            await asyncio.sleep(.04)
        raise AssertionError("Queue not drained")

    def create(label, module="employees"):
        ref = fs.put(module, label, b"abc", folder="001-s1" if module == "employees" else None)
        return ref, fs.safe_path(fs.metadata(ref)["key"])

    with tempfile.TemporaryDirectory() as tmp:
        get_settings().STORAGE_DIR = tmp
        old, photo = create("photo")
        ref, current = create("request")
        small, thumb = create("thumb")
        _, unrelated = create("unrelated")
        await db.execute("INSERT INTO sites(id,code,name) VALUES (901,'abc','sample')")
        await db.execute("""INSERT INTO employees(id,site_id,personnel_code,first_name,last_name,file_ref)
            VALUES (901,901,'001','A','B',$1)""", old)
        tx = db.transaction()
        await tx.start()
        await db.execute("UPDATE employees SET file_ref=NULL")
        await release.drain(other)
        await tx.rollback()
        assert photo.exists()
        await empty()
        async with release.worker():
            async with other.transaction():
                await other.execute("SELECT pg_advisory_xact_lock(875312004)")
                await db.execute("UPDATE employees SET file_ref=NULL")
                await asyncio.sleep(.2)
                assert photo.exists() and await db.fetchval("SELECT count(*) FROM storage_releases") == 1
            await empty()
            assert not photo.exists()
            await db.execute("""INSERT INTO profile_photo_requests(action,employee_id,file_ref,thumb_ref)
                VALUES ('upload',901,$1,$2)""", ref, small)
            async with db.transaction():
                await db.execute("UPDATE profile_photo_requests SET file_ref=NULL,thumb_ref=NULL,status='approved'")
                await db.execute("UPDATE employees SET file_ref=$1", ref)
            await empty()
            assert current.exists() and not thumb.exists() and unrelated.exists()
            print("Rollback, backup lock, delete, approval transfer, thumb and unrelated file passed")
            logo, path = create("logo", "branding")
            await db.execute("INSERT INTO system_settings(key,value) VALUES('app_logo_data',$1),('storage.copy.app_logo_data',$1)", logo)
            await db.execute("DELETE FROM system_settings WHERE key='storage.copy.app_logo_data'")
            await empty()
            assert path.exists()
            await db.execute("DELETE FROM system_settings WHERE key='app_logo_data'")
            await empty()
            assert not path.exists()
            print("Shared branding survives until last reference is deleted")
        apk, path = create("portal", "android")
        await db.execute("""INSERT INTO mobile_app_releases(uploaded_at,version_code,file_size,version_name,sha256,file_ref)
            VALUES(now(),1,3,'1.0',$1,$2)""", fs.digest(b"abc"), apk)
        await db.execute("DELETE FROM mobile_app_releases")
        path.write_bytes(b"xyz")
        await release.drain(other)
        assert path.exists() and await db.fetchval("SELECT count(*) FROM storage_releases") == 1
        path.write_bytes(b"abc")
        await db.execute("UPDATE storage_releases SET retry_at=now()")
        async with release.worker():
            await empty()
        assert not path.exists()
        print("APK hash mismatch protected, worker restart and retry passed")
    await db.close()
    await other.close()


if __name__ == "__main__":
    asyncio.run(main())
