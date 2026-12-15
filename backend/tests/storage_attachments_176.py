"""Use an empty local faipco_attachments_test at 176. Never touches production storage."""
import asyncio
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

import asyncpg
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.db.session import AsyncSessionLocal, engine
from app.services import file_store as fs, storage_release as release
from app.services.notice_service import NoticeService, NoticePermissionError


async def main():
    url = make_url(os.environ["DATABASE_URL"])
    assert url.host == "127.0.0.1" and url.database == "faipco_attachments_test" and not url.query
    assert url == make_url(get_settings().DATABASE_URL)
    db = await asyncpg.connect(url.set(drivername="postgresql").render_as_string(hide_password=False))
    assert not await db.fetchval("SELECT count(*) FROM sites")
    assert not await db.fetchval("SELECT count(*) FROM storage_releases")
    async def drain():
        await release.drain(db)
        assert not await db.fetchval("SELECT count(*) FROM storage_releases")

    def write(key):
        p = fs.safe_path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"abc")
        return p

    with tempfile.TemporaryDirectory() as tmp:
        cfg = get_settings()
        cfg.STORAGE_DIR, cfg.CAREERS_RESUME_DIR, cfg.OA_STORAGE_DIR = [str(Path(tmp)/x) for x in ("files","hr","oa")]
        await db.execute("""INSERT INTO sites(id,code,name) VALUES (901,'abc','sample');
          INSERT INTO users(id,username,password_hash) VALUES (901,'sample','unused');
          INSERT INTO notices(id,sender_id,title,body,status) VALUES (901,901,'x','x','published'),(902,901,'d','d','draft');
          INSERT INTO notice_reads(notice_id,user_id) VALUES(901,901)""")
        for nid in [901,902]:
            refs = [fs.put("notices","notice",b"abc",mime) for mime in ("image/png","application/pdf")]
            for ref in refs:
                await db.execute("""INSERT INTO notice_attachments(notice_id,size_bytes,file_name,content_type,file_ref)
                    VALUES($1,3,'x','sample',$2)""", nid, ref)
            async with AsyncSessionLocal() as session:
                svc = NoticeService(session)
                if nid == 901:
                    await svc.archive_notice(nid,901)
                    try:
                        await svc.delete_notice(nid,SimpleNamespace(id=902,is_superuser=False))
                    except NoticePermissionError:
                        await session.rollback()
                    else:
                        raise AssertionError("Missing permission check")
                    assert all(fs.read(r) for r in refs)
                await svc.delete_notice(nid,SimpleNamespace(id=901,is_superuser=False))
            await drain()
            assert not any(fs.read(r) for r in refs)
            assert await db.fetchval("SELECT is_deleted FROM notices WHERE id=$1",nid)
        assert await db.fetchval("SELECT count(*) FROM notice_reads WHERE notice_id=901") == 1
        assert not await db.fetchval("SELECT count(*) FROM notice_attachments")
        print("Published and draft attachments removed. Archive, permission, report and read receipt passed")
        a,b = ("a"*48+".pdf","b"*48+".pdf")
        p,q = write("recruitment/"+a),write("recruitment/"+b)
        for i,details in enumerate([{"_files":{"one":a,"two":b}}, {"_resume_file":a}]):
            await db.execute("""INSERT INTO career_applications(id,full_name,details,requested_position,mobile)
                VALUES ($1,'x',$2,'x','')""", i+901,json.dumps(details))
        await db.execute("DELETE FROM career_applications WHERE id=901")
        await drain()
        assert p.exists() and not q.exists()
        await db.execute("DELETE FROM career_applications WHERE id=902")
        await drain()
        assert not p.exists()
        print("Shared, legacy and form PDFs passed")
        key = "objects/2026/01/"+"c"*32
        path = write("automation/"+key)
        await db.execute("""INSERT INTO oa_files(original_name,storage_key,size,sha256,status,state)
            VALUES('x',$1,3,$2,'clean','temp')""",key,fs.digest(b"abc"))
        await db.execute("DELETE FROM oa_files")
        await drain()
        assert not path.exists()
        print("Automation removal passed")
        await db.execute("""INSERT INTO employees(id,site_id,personnel_code,first_name,last_name)
                           VALUES (901,901,'001','A','B');
                           INSERT INTO family_profiles(id,employee_id) VALUES(901,901)""")
        ref = fs.put("family","doc",b"abc",folder="001-s901")
        await db.execute("""INSERT INTO family_documents(profile_id,doc_type,file_name,content_type,size_bytes,file_ref)
            VALUES(901,'other','x.pdf','application/pdf',3,$1)""",ref)
        await db.execute("DELETE FROM family_documents")
        await drain()
        assert not fs.read(ref)
        print("Family document passed")
        for statement in [
                "INSERT INTO insurance_contracts(id,title,config) VALUES(1,'test','{}')",
                """INSERT INTO insurance_registrations(id,birth_date,gender,marital_status,national_id,birth_certificate_no,mobile_number,employment_date,insurance_no,bank_code,account_number,sheba,account_type,account_owner,account_owner_national_id,employee_id,personnel_code,first_name,last_name,father_name)
                VALUES(901,'',1,1,'','','','','',1,'','',1,'','',901,'0012','a','b','c')""",
                """INSERT INTO insurance_members(id,marital_status,registration_id,member_type,relation_code,dependency_code,first_name,last_name,father_name,birth_date,gender,national_id,birth_certificate_no,mobile_number)
                VALUES(901,1,901,'pending',1,1,'x','y','z','',1,'','','')""",
        ]:
            await db.execute(statement)
        ref = fs.put("insurance","contract-1",b"abc",folder="001-s901")
        await db.execute("""INSERT INTO insurance_documents(content_type,size_bytes,member_id,file_name,file_ref)
            VALUES('application/pdf',3,901,'abc.pdf',$1)""",ref)
        await db.execute("DELETE FROM insurance_members WHERE id=901")
        await drain()
        assert not fs.read(ref)
        print("Insurance document cascade passed")
    await db.close()
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
