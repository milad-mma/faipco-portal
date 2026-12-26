"""Run directly in a disposable local database migrated to 174. Never targets a live site."""

import asyncio
import json
import os
import subprocess
import tempfile
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url


async def main():
    url = make_url(os.environ["DATABASE_URL"])
    assert url.host == "127.0.0.1" and url.database == "faipco_storage_test" and not url.query
    from app.core.config import get_settings
    from app.db.session import engine, AsyncSessionLocal
    from app.services import (
        file_store as fs,
        storage_migration as migration,
        storage_archive as sa,
        backup_archive as ba,
    )
    from app.services.system_settings_service import SystemSettingsService

    assert make_url(get_settings().DATABASE_URL) == url
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        cfg = get_settings()
        cfg.STORAGE_DIR = str(base / "storage")
        cfg.OA_STORAGE_DIR = str(base / "oa")
        cfg.CAREERS_RESUME_DIR = str(base / "hr")
        ba.BACKUP_DIR = base / "backups"
        name = "a" * 48 + ".pdf"
        oa = "objects/2026/05/" + "c" * 32
        for key in ("recruitment/" + name, "automation/" + oa):
            path = fs.safe_path(key)
            path.parent.mkdir(mode=0o700, parents=True)
            path.write_bytes(b"abc")
        async with engine.begin() as conn:
            assert not await conn.scalar(text("SELECT count(*) FROM employees"))
            for sql in [
                "INSERT INTO sites(id,code,name) VALUES (990,'abc','sample')",
                "INSERT INTO users(id,username,password_hash) VALUES (990,'sample','unused')",
                "INSERT INTO employees(id,site_id,personnel_code,first_name,last_name,photo_thumbnail) VALUES (990,990,'0012','A','B','abc')",
                "INSERT INTO notices(id,sender_id,title,body) VALUES (990,990,'sample','sample')",
                "INSERT INTO notice_attachments(notice_id,size_bytes,file_name,content_type,data) VALUES(990,3,'x.pdf','application/pdf','abc')",
                "INSERT INTO profile_photo_requests(action,employee_id,image,thumbnail) VALUES('upload',990,'abc','abc')",
                "INSERT INTO family_profiles(id,employee_id) VALUES(990,990)",
                "INSERT INTO family_documents(profile_id,doc_type,file_name,content_type,size_bytes,data) VALUES(990,'other','x.pdf','application/pdf',3,'abc')",
                "INSERT INTO insurance_contracts(id,title,config) VALUES(1,'test','{}')",
                """INSERT INTO insurance_registrations(id,birth_date,gender,marital_status,national_id,birth_certificate_no,mobile_number,employment_date,insurance_no,bank_code,account_number,sheba,account_type,account_owner,account_owner_national_id,employee_id,personnel_code,first_name,last_name,father_name)
                VALUES(990,'',1,1,'','','','','',1,'','',1,'','',990,'0012','a','b','c')""",
                """INSERT INTO insurance_members(id,marital_status,registration_id,member_type,relation_code,dependency_code,first_name,last_name,father_name,birth_date,gender,national_id,birth_certificate_no,mobile_number)
                VALUES(990,1,990,'pending',1,1,'x','y','z','',1,'','','')""",
                "INSERT INTO insurance_documents(content_type,size_bytes,member_id,file_name,data) VALUES('application/pdf',3,990,'x.pdf','abc')",
                "INSERT INTO mobile_app_releases(uploaded_at,version_code,file_size,version_name,sha256,data) VALUES(now(),1,3,'1.0',:sha,'abc')",
                "INSERT INTO system_settings(key,value) VALUES('app_logo_data','YWJj'),('surface_logo_test_data','YWJj')",
                "INSERT INTO oa_files(original_name,storage_key,size,sha256,status,state) VALUES('x',:oa,3,:sha,'clean','linked')",
                """INSERT INTO career_applications(full_name,details,requested_position,mobile) VALUES('a',CAST(:details AS json),'x','')""",
            ]:
                await conn.execute(
                    text(sql),
                    dict(oa=oa, sha=fs.digest(b"abc"), details=json.dumps({"_files": {"resume": name}})),
                )
        async with AsyncSessionLocal() as db:
            before = await migration.audit(db)
            assert before["pending"] == 9, before
            state = await migration.migrate(db)
            assert state["pending"] == 0 and state["legacy"] == 9, state
            await db.commit()
            refs = await migration.inventory(db)
            assert len(refs) == 11
            assert any("0012-s990/" in k for k in refs)
            assert await migration.migrate(db) == state
            await db.commit()
            assert (await migration.inventory(db)).keys() == refs.keys()
            await db.rollback()
            print("Copy: verified 9 source fields, 11 external files. Retry unchanged.")
            for password in [None, "sample-pass"]:
                built = await ba.build_archive(password=password)
                stage = base / "stage"
                result = ba.stage_zip(built["path"], stage, password)
                assert result["files_dir"] is None
                archive = built["storage_path"]
                if password:
                    try:
                        sa.restore_storage(archive, "bad", result)
                    except (RuntimeError, ValueError):
                        pass
                    else:
                        raise AssertionError("wrong password accepted")
                try:
                    sa.restore_storage(archive, password, {**result, "set_id": "bad"})
                except ba.ArchiveError:
                    pass
                else:
                    raise AssertionError("mismatched pair accepted")
                paths = [fs.safe_path(k) for k in refs]
                for path in paths:
                    path.unlink()
                assert not any(p.exists() for p in paths)
                verified = sa.restore_storage(archive, password, result)
                assert all(p.read_bytes() == b"abc" for p in paths)
                assert sa.restore_storage(archive, password) == verified
                paths[0].write_bytes(b"corrupt")
                try:
                    sa.restore_storage(archive, password, result)
                except ba.ArchiveError:
                    pass
                else:
                    raise AssertionError("overwritten")
                assert paths[0].read_bytes() == b"corrupt"
                try:
                    await migration.migrate(db, finalize=True, verified=verified)
                except ValueError:
                    await db.rollback()
                else:
                    raise AssertionError("removed originals despite corruption")
                paths[0].unlink()
                sa.restore_storage(archive, password)
                print(
                    "Round trip, pair matching, conflict preservation, standalone restore passed. AES",
                    bool(password),
                )
            from app.storage_admin import verify_pair

            assert verify_pair(built["path"], archive, password) == verified
            final = await migration.migrate(db, finalize=True, verified=verified)
            assert final["legacy"] == 0
            await db.commit()
            assert (await SystemSettingsService(db).get_logo("app_logo"))[0] == b"abc"
            assert (await migration.inventory(db)).keys() == refs.keys()
            await db.rollback()
            from app.services.backup_settings_service import BackupSettingsService, run_scheduled_backup

            settings = await BackupSettingsService(db).get_settings()
            settings.local_enabled = True
            settings.local_path = str(base / "destination")
            settings.retention_count = 1
            await db.commit()
            run = await run_scheduled_backup(db)
            assert run["ok"], run
            assert {p.name for p in (base / "destination").glob("*.zip")} == {
                run["filename"],
                run["storage_filename"],
            }
            previous = run
            run = await run_scheduled_backup(db)
            assert run["ok"] and run["filename"] != previous["filename"], run
            assert {p.name for p in (base / "destination").glob("*.zip")} == {
                run["filename"], run["storage_filename"],
            }
            print("Scheduled local backup: both files verified, count=1 applied after second pair")
            run = await run_scheduled_backup(db, trigger="download", send_to_destinations=False, keep_file=True)
            assert run["ok"], run
            built = {
                "path": ba.backup_dir() / run["filename"],
                "storage_path": ba.backup_dir() / run["storage_filename"],
            }
            stage = ba.stage_zip(built["path"], base / "final", None)
            for path in paths:
                path.unlink()
            subprocess.run(
                [
                    "pg_restore",
                    "--no-owner",
                    "--no-privileges",
                    "--single-transaction",
                    "--host",
                    url.host,
                    "--port",
                    str(url.port),
                    "--username",
                    url.username,
                    "--dbname",
                    "faipco_storage_recovered",
                    str(stage["dump"]),
                ],
                env={**os.environ, "PGPASSWORD": url.password or ""},
                check=True,
            )
            from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession

            restored = create_async_engine(url.set(database="faipco_storage_recovered"))
            async with AsyncSession(restored) as conn:
                report = await migration.audit(conn)
                assert report["legacy"] == 0 and sum(g["missing"] for g in report["groups"].values()) == 11
                assert (await SystemSettingsService(conn).get_logo("app_logo")) is None
                sa.restore_storage(built["storage_path"], None, stage)
                assert (await migration.audit(conn))["groups"] == final["groups"]
            await restored.dispose()
            print("pg_restore standalone with 11 missing files, then add files: passed")
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
