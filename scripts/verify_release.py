"""Read-only deployment evidence. Run with the portal venv from backend/."""
import hashlib
import sys
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.core.config import get_settings


def schema(conn, phase):
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    heads = scripts.get_heads()
    current = MigrationContext.configure(conn).get_current_heads()
    print(f"[FAIPCO-DEPLOY] schema_{phase}={','.join(current) or 'empty'} target={','.join(heads)}")
    if len(heads) != 1 or len(current) > 1:
        raise RuntimeError("Expected a single migration chain")
    if phase == "before":
        # Fail before upgrade if the installed revision cannot advance to this head.
        if current:
            list(scripts.iterate_revisions(heads[0], current[0]))
    elif tuple(heads) != current:
        raise RuntimeError("Database revision differs from the target head")


def apk(conn):
    from app.services.file_store import read
    row = conn.execute(text("""
        SELECT version_code, file_size, sha256, file_ref, data
        FROM mobile_app_releases ORDER BY version_code DESC LIMIT 1
    """)).first()
    if row is None:
        print("[FAIPCO-DEPLOY] apk=none")
        return
    data = read(row.file_ref, row.data, "android")
    if not data or len(data) != row.file_size or hashlib.sha256(data).hexdigest() != row.sha256:
        raise RuntimeError("APK unavailable or checksum mismatch")
    print(f"[FAIPCO-DEPLOY] apk_code={row.version_code} apk_sha256={row.sha256}")


def main(phase):
    url = make_url(get_settings().DATABASE_URL).set(drivername="postgresql+psycopg2")
    with create_engine(url, connect_args={"connect_timeout": 5}).connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        conn.execute(text("SET LOCAL statement_timeout = '10s'"))
        if phase == "apk":
            apk(conn)
        else:
            schema(conn, phase)


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception as exc:
        # Never echo connection strings, SQL parameters or file contents in the panel.
        sys.exit(f"Deployment evidence unavailable: {type(exc).__name__}")
