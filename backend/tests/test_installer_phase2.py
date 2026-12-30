"""Private temporary repo. The optional credential test accepts an isolated local PG only."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[2]
INSTALL = (ROOT / "install.sh").read_text()
SCRIPT = ROOT / "scripts/installer_safety.py"
spec = importlib.util.spec_from_file_location("installer_guard", SCRIPT)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def test_cleanup_owned_inactive_only(tmp_path):
    releases = tmp_path / "frontend/releases"
    releases.mkdir(parents=True)
    releases = guard.workspace(tmp_path)
    old = int(time.time()) - 2 * 86400
    dead = subprocess.Popen(["true"])
    dead.wait()

    def folder(name, owner=dead.pid):
        path = releases / name
        path.mkdir(mode=0o700)
        if guard.TEMP.fullmatch(name):
            guard.mark(path, owner)
            record = json.loads(os.getxattr(path, guard.TAG))
            record[-1] = old
            os.setxattr(path, guard.TAG, json.dumps(record).encode())
        os.utime(path, (old, old))
        return path

    a, b = folder(".source.12345678"), folder(".staging.Abcdef09")
    live = folder(".staging.12345678")
    (tmp_path / "frontend/dist").symlink_to(live)
    current = folder(".source.23456789", os.getpid())
    fresh = folder(".source.00000001")
    os.utime(fresh, None)
    unmarked = folder(".source.00000002")
    os.removexattr(unmarked, guard.TAG)
    bad = folder(".source.00000003")
    os.setxattr(bad, guard.TAG, os.getxattr(a, guard.TAG))
    writable = folder(".source.00000004")
    writable.chmod(0o777)
    keep = [live, current, fresh, unmarked, bad, writable, folder("build-123"), folder("legacy-1")]
    link = releases / ".source.00000005"
    link.symlink_to(keep[-1])
    (a / "external").symlink_to(current)
    os.utime(a, (old, old))
    lock = tmp_path / "lock"
    with lock.open("w") as stream:
        with pytest.raises(RuntimeError):
            guard.prune(tmp_path, stream.fileno(), SCRIPT)
        assert a.exists()
        guard.prune(tmp_path, stream.fileno(), lock)
        guard.prune(tmp_path, stream.fileno(), lock)
    assert not a.exists() and not b.exists()
    assert link.is_symlink() and all(path.exists() for path in keep)


@pytest.mark.parametrize("fail", ["none", "restart", "storage"])
def test_systemd_detail_without_host_services(tmp_path, fail):
    timer = INSTALL[INSTALL.index('TIMING_STEP=""') : INSTALL.index("# If any command fails")]
    body = INSTALL[INSTALL.index("configure_systemd() {") : INSTALL.index("resolve_ssl_mode() {")]
    for folder in ("systemd/system", "sudoers.d"):
        (tmp_path / folder).mkdir(parents=True)
    body = body.replace("/etc/", str(tmp_path) + "/")
    body = body.replace("/run/faipco-drain-", str(tmp_path) + "/faipco-drain-")
    command = timer + body + """
INSTALL_DIR=$1
BACKEND_PORT=8000
mock_fail=$2
log(){ :; }
find(){ :; }
visudo(){ :; }
verify_private_storage(){ [[ $mock_fail != storage ]]; }
systemctl(){
  if [[ $1 == show && $4 == InvocationID ]]; then
    echo aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
  elif [[ $1 == show ]]; then
    echo ActiveExitTimestampMonotonic=1000000
    echo InactiveEnterTimestampMonotonic=2467000
    echo InactiveExitTimestampMonotonic=2490000
    echo ActiveEnterTimestampMonotonic=2500000
  elif [[ $1 == restart ]]; then
    [[ -d "$INSTALL_DIR/faipco-drain-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" ]] || return 11
    [[ $mock_fail != restart ]]
  fi
}
timing start
trap 'rc=$?; if (( rc )); then timing finish "" failed; fi' EXIT
timing step 7_services
timing part systemd
configure_systemd
timing part nginx
timing finish
"""
    result = subprocess.run(["bash", "-euc", command, "_", tmp_path, fail], text=True, capture_output=True)
    assert (result.returncode == 0) == (fail == "none"), result.stderr
    assert not list(tmp_path.glob("faipco-drain-*"))
    if fail != "none":
        assert f"detail={fail} status=failed" in result.stdout
        assert "part=systemd status=failed" in result.stdout
    else:
        for name in ("unit_file", "ownership", "storage", "sudoers", "daemon_reload", "enable", "restart"):
            assert result.stdout.count(f"detail={name} status=ok") == 1
        assert "part=systemd status=ok" in result.stdout
        assert "detail=stop status=ok seconds=1.467000" in result.stdout
        assert "detail=start status=ok seconds=0.010000" in result.stdout


@pytest.mark.skipif(not os.getenv("PHASE2_PG"), reason="Dedicated disposable local PG only")
def test_read_only_credentials(tmp_path):
    import psycopg2
    from cryptography.fernet import Fernet
    from sqlalchemy.engine import make_url
    from app.core.stored_credentials import CREDENTIAL_COLUMNS

    url = make_url(os.environ["PHASE2_PG"])
    assert url.host == "127.0.0.1" and url.database == "faipco_guard_test" and not url.query
    conn = psycopg2.connect(url.set(drivername="postgresql").render_as_string(hide_password=False))
    conn.autocommit = True
    cur = conn.cursor()
    assert not cur.execute("SELECT COUNT(*) FROM pg_tables WHERE schemaname='public'") and cur.fetchone() == (
        0,
    )
    backend = tmp_path / "backend"
    core = backend / "app/core"
    core.mkdir(parents=True)
    for n in ("config.py", "stored_credentials.py"):
        shutil.copy(ROOT / "backend/app/core" / n, core)
    key = Fernet.generate_key()
    secret = "synthetic-only-credential"
    encrypted = Fernet(key).encrypt(secret.encode()).decode()
    envfile = backend / ".env"
    target = url.render_as_string(hide_password=False)

    def run(key_bytes, ok):
        envfile.write_text(
            f"DATABASE_URL={target}\nDB_CREDENTIALS_ENCRYPTION_KEY={key_bytes.decode()}\nSECRET_KEY={'X'*40}\n"
        )
        original = envfile.read_bytes()
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-", "credentials", tmp_path],
            input=SCRIPT.read_text(),
            env={"PATH": os.environ["PATH"]},
            text=True,
            capture_output=True,
            timeout=20,
        )
        assert original == envfile.read_bytes()
        assert all(
            v not in result.stdout + result.stderr for v in (secret, key_bytes.decode(), encrypted, target)
        )
        assert (result.returncode == 0) == ok, result.stderr

    run(key, True)
    cur.execute("CREATE TABLE alembic_version(version_num text)")
    for name, cols in CREDENTIAL_COLUMNS.items():
        cur.execute(f"CREATE TABLE {name} (" + ",".join(c + " text" for c in cols) + ")")
        cur.execute(
            f"INSERT INTO {name} VALUES (" + ",".join(["%s"] * len(cols)) + ")", [encrypted] * len(cols)
        )
    run(key, True)
    run(Fernet.generate_key(), False)
    run(b"malformed-placeholder", False)
    for name, cols in CREDENTIAL_COLUMNS.items():
        cur.execute(f"SELECT * FROM {name}")
        assert cur.fetchone() == (encrypted,) * len(cols)
    cur.execute("UPDATE sms_settings SET api_key_encrypted='corrupt'")
    run(key, False)
    cur.execute("SELECT api_key_encrypted FROM sms_settings")
    assert cur.fetchone() == ("corrupt",)
    conn.close()


def test_http_health_and_worker(tmp_path):
    """Real curl on loopback. A 200 fallback page and a stale service worker are errors."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    worker = tmp_path / "frontend/dist/sw.js"
    worker.parent.mkdir(parents=True)
    worker.write_bytes(b"/* fixture */\n")
    replies = {"/api/health": b'{"status":"ok"}', "/sw.js": worker.read_bytes()}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(replies[self.path])

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            functions = INSTALL[INSTALL.index("health_json() {") : INSTALL.index("verify_active_release() {")]
            command = functions.replace("http://127.0.0.1", f"http://127.0.0.1:{server.server_port}")
            command += '\nerr(){ echo "$1"; }; DIRECT_SSL=false; INSTALL_DIR="$1"; proxy_check "$2"'

            def ok(phase):
                return (
                    subprocess.run(
                        ["bash", "-euo", "pipefail", "-c", command, "_", tmp_path, phase],
                        capture_output=True,
                        timeout=10,
                    ).returncode
                    == 0
                )

            assert ok("before") and ok("after")
            replies["/sw.js"] = b"/* stale */"
            assert ok("before") and not ok("after")
            for bad in (b"<html>not an API</html>", b'{"status":"failed"}', b"{}"):
                replies["/api/health"] = bad
                assert not ok("before")
        finally:
            server.shutdown()
            thread.join(timeout=3)

def test_private_workspace_rejects_replaced_directory(tmp_path, monkeypatch):
    releases = tmp_path / "frontend/releases"
    releases.mkdir(parents=True)
    old = releases / ".source.12345678"
    old.mkdir()
    target = releases / ".faipco-build"
    target.symlink_to(old)
    with pytest.raises(ValueError):
        guard.workspace(tmp_path)
    target.unlink()
    target.mkdir(mode=0o755)
    with pytest.raises(ValueError):
        guard.workspace(tmp_path)
    target.chmod(0o700)
    assert guard.workspace(tmp_path) == target
    monkeypatch.setattr(guard.os, "geteuid", lambda: target.stat().st_uid+1)
    with pytest.raises(ValueError):
        guard.workspace(tmp_path)
    assert old.exists()
