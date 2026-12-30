"""Local Git, synthetic builds, no package downloads, system services or real DB."""
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("failure", ["disk", "npm", "build", "invalid", "migration", "served", "none"])
def test_deploy_boundaries(tmp_path, failure):
    repo, live = tmp_path / "origin", tmp_path / "live"
    repo.mkdir()
    env = dict(os.environ, HOME=str(tmp_path), GIT_CONFIG_GLOBAL=str(tmp_path / "gitconfig"),
               FAIL=failure, TRACE=str(tmp_path / "trace"), FAIPCO_INSTALL_DIR=str(live))
    def git(*args):
        return subprocess.check_output(["git", "-C", repo, *args], env=env, text=True).strip()

    git("init", "-q", "-b", "main")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    (repo / "frontend").mkdir()
    (repo / "scripts").mkdir()
    shutil.copy(ROOT / "scripts/activate_frontend_release.py", repo / "scripts")
    script = (ROOT / "install.sh").read_text()
    script = script.replace("/run/lock", str(tmp_path)).replace("/var/log/faipco-install.log", str(tmp_path / "log"))
    assert script.count('main "$@"') == 1
    script = script.replace('main "$@"', r'''
for stub in require_root setup_logging resolve_ssl_mode ensure_swap install_prerequisites \
  setup_office_automation_files install_nodejs install_postgresql setup_backend setup_database \
  track_initial_admin preflight_checks configure_systemd configure_nginx seed_and_create_admin \
  configure_firewall print_summary sleep chown; do
  eval "$stub() { :; }"
done
resolve_target() { echo "$PIN_REF $PIN_SHA"; }
stat() {
  if [[ "$FAIL" == disk && "$1" == -f ]]; then echo "1 4096 50 100"; else command stat "$@"; fi
}
npm() {
  [[ "$(cat fixture)" == target ]] || return 5
  if [[ "$1" == ci ]]; then [[ "$FAIL" != npm ]]; return; fi
  [[ "$FAIL" != build ]] || return 6
  [[ "$*" == "run build -- --outDir $FRONTEND_STAGED_DIST --no-emptyOutDir" ]] || return 8
  mkdir -p "$FRONTEND_STAGED_DIST/assets"
  touch "$FRONTEND_STAGED_DIST/index.html" "$FRONTEND_STAGED_DIST/assets/app.js"
  printf '{"build":"staged"}' > "$FRONTEND_STAGED_DIST/version.json"
  if [[ "$FAIL" != invalid ]]; then printf '%0300d' 0 > "$FRONTEND_STAGED_DIST/sw.js"; fi
}
run_migrations() {
  DEPLOY_PHASE=migration
  echo migration >> "$TRACE"
  [[ "$FAIL" != migration ]]
}
curl() {
  case "${!#}" in
    */api/v1/system/version) printf '{"commit":"%s","running_commit":"%s"}' "$TARGET_SHA" "$TARGET_SHA" ;;
    */version.json) if [[ "$FAIL" == served ]]; then echo '{"build":"wrong"}'; else echo '{"build":"staged"}'; fi ;;
    *) return 7 ;;
  esac
}
publish_frontend_release() { DEPLOY_PHASE=verification; verify_active_release; }
main "$@"
''')
    (repo / "install.sh").write_text(script)
    def commit(label):
        (repo / "frontend/fixture").write_text(label)
        git("add", ".")
        git("commit", "-qm", label)
        return git("rev-parse", "HEAD")
    old = commit("old")
    git("clone", "-q", str(repo), str(live))
    new = commit("target")
    (live / "backend").mkdir()
    config = live / "backend/.env"
    original = f"UPDATE_CHANNEL=branch\nVAPID_PUBLIC_KEY=fixture\nAPP_COMMIT={old}\nDB_CREDENTIALS_ENCRYPTION_KEY=sentinel\n"
    config.write_text(original)
    (live / "frontend/dist").mkdir()
    (live / "frontend/dist/index.html").write_text("live")
    result = subprocess.run(["bash", str(live / "install.sh"), "--panel-target", "branch", "main", new],
                            cwd=live, env=env, capture_output=True, text=True, timeout=20)
    log = (tmp_path / "log").read_text()
    assert (result.returncode == 0) == (failure == "none"), result.stdout + result.stderr
    assert ("updated successfully" in log) == (failure == "none")
    assert "DB_CREDENTIALS_ENCRYPTION_KEY=sentinel" in config.read_text()
    assert not list((live / "frontend/releases").glob(".source.*"))
    if failure in ("disk", "npm", "build", "invalid"):
        assert not (tmp_path / "trace").exists()
        assert git("-C", str(live), "rev-parse", "HEAD") == old
        assert config.read_text() == original
        assert ("phase=disk_check" if failure == "disk" else "phase=frontend_build") in log
        assert not list((live / "frontend/releases").glob(".staging.*"))
        assert (live / "frontend/dist/index.html").read_text() == "live"
    else:
        assert git("-C", str(live), "rev-parse", "HEAD") == new
        assert (tmp_path / "trace").read_text() == "migration\n"
        assert ("APP_COMMIT=" + (old if failure == "migration" else new)) in config.read_text()
        if failure != "none":
            assert "phase=" + ("migration" if failure == "migration" else "verification") in log


def test_update_status_requires_terminal_marker(tmp_path, monkeypatch):
    from app.services import update_service as service
    marker, log = tmp_path / "offset", tmp_path / "install.log"
    monkeypatch.setattr(service, "_UPDATE_OFFSET_MARKER", marker)
    monkeypatch.setattr(service, "_UPDATE_LOG_PATH", log)
    status = SimpleNamespace(stdout=b"inactive")
    monkeypatch.setattr(service.subprocess, "run", lambda *a, **k: status)
    success = "[FAIPCO-RESULT] FAIPCO Portal updated successfully\n"
    marker.write_text(str(len(success)))
    log.write_text(success + "package updated successfully\n")
    assert service.get_update_status()["is_unknown"]
    log.write_text(success * 2)
    assert service.get_update_status()["is_finished"]
    status.stdout = b"active"
    assert service.get_update_status()["is_running"]
    status.stdout = b"inactive"
    log.write_text(success * 2 + "[FAIPCO-RESULT] Install failed at line 42 (exit code: 1). phase=migration\n")
    result = service.get_update_status()
    assert result["is_failed"] and not result["is_finished"] and result["failed_phase"] == "migration"
    marker.write_text("invalid")
    assert service.get_update_status()["is_unknown"]


def test_apk_evidence_enforces_contents(capsys):
    import hashlib
    import runpy
    verify = runpy.run_path(str(ROOT / "scripts/verify_release.py"))
    row = SimpleNamespace(version_code=10011, file_size=3, file_ref=None,
                          data=b"apk", sha256=hashlib.sha256(b"apk").hexdigest())
    conn = SimpleNamespace(execute=lambda _: SimpleNamespace(first=lambda: row))
    verify["apk"](conn)
    assert row.sha256 in capsys.readouterr().out
    row.data = b"bad"
    with pytest.raises(RuntimeError):
        verify["apk"](conn)
