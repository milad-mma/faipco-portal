"""Run the installer against temporary local Git repositories without OS changes."""
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("channel,compatible", [("branch", True), ("tag", True), ("tag", False)])
def test_approved_installer_runs_once(tmp_path, channel, compatible):
    repo, live = tmp_path / "origin", tmp_path / "live"
    repo.mkdir()
    env = {**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig")}
    def git(*args):
        return subprocess.check_output(["git", "-C", repo, *args], env=env, text=True).strip()
    git("init", "-q", "-b", "main")
    git("config", "user.email", "tester@example.invalid")
    git("config", "user.name", "Test")
    script = (ROOT / "install.sh").read_text()
    script = script.replace("/run/lock", str(tmp_path)).replace("/var/log/faipco-install.log", str(tmp_path / "log"))
    script = script.replace('main "$@"', '''require_root() { :; }
setup_logging() { echo LOGGING; }
resolve_ssl_mode() { :; }
resolve_target() { echo "$PIN_REF $PIN_SHA"; }
main "$@"''')
    script = script.replace('  stage "Step 1 - Installing prerequisites"', '''  echo "PAYLOAD_VERSION $TARGET_SHA $UPDATE_CHANNEL"
  return 0''')
    def commit(label):
        (repo / "install.sh").write_text(script.replace("PAYLOAD_VERSION", label))
        git("add", "install.sh")
        git("commit", "-qm", label)
        return git("rev-parse", "HEAD")
    old = commit("STALE")
    git("clone", "-q", str(repo), str(live))
    if not compatible:
        script = script.replace("# FAIPCO_TARGET_CONTEXT_V1", "# previous protocol")
    sha = commit("APPROVED")
    git("tag", "v1.0.12")
    commit("NEWER")
    (live / "backend").mkdir()
    (live / "backend/.env").write_text(f"UPDATE_CHANNEL={channel}\n")
    ref = "main" if channel == "branch" else "v1.0.12"
    result = subprocess.run(["bash", str(live / "install.sh"), "--panel-target", channel, ref, sha],
                            env=env, cwd=live, capture_output=True, text=True, timeout=15)
    if not compatible:
        assert result.returncode != 0
        assert git("-C", str(live), "rev-parse", "HEAD") == old
        return
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("LOGGING") == 1
    assert result.stdout.count(f"APPROVED {sha} {channel}") == 1
    assert "STALE" not in result.stdout and "NEWER" not in result.stdout


def test_storage_preflight(tmp_path):
    import sys
    code = (ROOT / "install.sh").read_text().split("<<'PYSTORE'\n")[1].split("\nPYSTORE")[0]
    storage = tmp_path / "storage"
    env = {**os.environ, "STORAGE_DIR": str(storage), "OA_STORAGE_DIR": str(tmp_path / "oa")}
    env.setdefault("DATABASE_URL", "postgresql+asyncpg://localhost/test")
    env.setdefault("SECRET_KEY", os.urandom(32).hex())
    env.setdefault("DB_CREDENTIALS_ENCRYPTION_KEY", "unused-in-storage-test")
    def probe():
        return subprocess.run([sys.executable, "-c", code], cwd=ROOT / "backend",
                              env=env, capture_output=True, text=True)
    result = probe()
    assert result.returncode == 0, result.stderr
    assert not list(storage.iterdir()) and not list((tmp_path / "oa/objects").iterdir())
    storage.rmdir()
    storage.write_text("existing data")
    assert probe().returncode != 0 and storage.read_text() == "existing data"
