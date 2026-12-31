"""Local Git, synthetic builds, no package downloads, system services or real DB."""
import os
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("failure", ["disk", "npm", "build", "invalid", "migration", "served", "credentials", "api", "proxy", "inactive", "worker", "none"])
def test_deploy_boundaries(tmp_path, failure):
    run_install(tmp_path, failure, "current")


@pytest.mark.parametrize("bootstrap", ["previous", "delayed_build", "broadcast_warning", "repair", "force"])
def test_alternate_install_paths(tmp_path, bootstrap):
    run_install(tmp_path, "none", bootstrap)


@pytest.mark.parametrize("bootstrap", ["current", "repair", "force"])
def test_scoped_panel_install(tmp_path, bootstrap):
    run_install(tmp_path, "none", bootstrap, panel=True)


def run_install(tmp_path, failure, bootstrap, panel=False):
    repo, live = tmp_path / "origin", tmp_path / "live"
    repo.mkdir()
    env = dict(os.environ, HOME=str(tmp_path), GIT_CONFIG_GLOBAL=str(tmp_path / "gitconfig"),
               FAIL=failure, BOOT=bootstrap, TRACE=str(tmp_path / "trace"), FAIPCO_INSTALL_DIR=str(live))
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
for stub in require_root resolve_ssl_mode ensure_swap install_prerequisites \
  setup_office_automation_files install_nodejs install_postgresql setup_backend setup_database \
  track_initial_admin preflight_checks configure_systemd configure_nginx seed_and_create_admin \
  configure_firewall print_summary sleep chown; do
  eval "$stub() { :; }"
done
configure_systemd() { timing_read; RESTART_RETURN=$TIMING_NOW; }
resolve_target() {
  if [[ "$BOOT" == repair ]]; then exit 75; fi
  if [[ "$BOOT" == force ]]; then echo "main $(git -C "$INSTALL_DIR" rev-parse HEAD)"; else echo "$PIN_REF $PIN_SHA"; fi
}
schema_ready(){ :; }
install_state(){ [[ "$1" == begin || "$1" == record || "$1" == save-node ]]; }
packages_ready(){ :; }
installer_safety() {
  if [[ "$1" == prepare ]]; then mkdir -p -m 700 "$INSTALL_DIR/frontend/releases/.faipco-build"; fi
  if [[ "$1" == credentials && "$FAIL" == credentials ]]; then return 1; fi
  return 0
}
systemctl() { [[ "$1" == is-active && "$FAIL" != inactive ]]; }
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
    */api/health)
      if [[ "$FAIL" == api || ( "$FAIL" == proxy && "${!#}" != *:8000/* ) ]]; then
        echo '<html>fallback</html>'
      else
        echo '{"status":"ok","app":"test"}'
      fi ;;
    */sw.js) if [[ "$FAIL" == worker ]]; then echo old; else cat "$INSTALL_DIR/frontend/dist/sw.js"; fi ;;
    */api/v1/system/version) printf '{"commit":"%s","running_commit":"%s"}' "$TARGET_SHA" "$TARGET_SHA" ;;
    */version.json) if [[ "$FAIL" == served ]]; then echo '{"build":"wrong"}'; else echo '{"build":"staged"}'; fi ;;
    *) return 7 ;;
  esac
}
timeout() { echo unexpected-report >> "$TRACE"; return 124; }
# The release switch is real. Only external service effects are simulated.
setup_backend() {
  mkdir -p "$INSTALL_DIR/backend/.venv/bin"
  cat > "$INSTALL_DIR/backend/.venv/bin/python" <<'STUB'
#!/bin/bash
case "$1" in
  */activate_frontend_release.py) exec python3 "$@" ;;
  scripts/publish_release_event.py) [[ "$BOOT" != broadcast_warning ]] ;;
  -m) [[ "$2" == scripts.generate_vapid_keys ]] || exit 99; printf 'fixture-public\nfixture-private\n' ;;
  -) cat >/dev/null ;;
  *) exit 99 ;;
esac
STUB
  chmod +x "$INSTALL_DIR/backend/.venv/bin/python"
}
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
    if bootstrap == "delayed_build":
        original = original.replace("VAPID_PUBLIC_KEY=fixture", "")
    if bootstrap == "previous":
        # Emulate the r24 five-field exec protocol, without changing the target.
        path = live / "install.sh"
        path.write_text(script.replace(' "$6" "$7")', ')').replace("shift 7", "shift 5")
                        .replace(' "$TIMING_START" "$TIMING_STEP_START" "${INSTALL_ARGS[@]}"', ' "${INSTALL_ARGS[@]}"'))
    if bootstrap in ("repair", "force"):
        git("-C", str(live), "fetch", "origin")
        git("-C", str(live), "checkout", "--detach", new)
        original = original.replace(old, new) + "APP_VERSION=untagged\nUPDATE_BRANCH=main\n"
    config.write_text(original)
    (live / "frontend/dist").mkdir()
    (live / "frontend/dist/index.html").write_text("live")
    args = ["--" + bootstrap] if bootstrap in ("force", "repair") else ["--panel-target", "branch", "main", new]
    if bootstrap == "force":
        env["FAIPCO_BRANCH"] = "main"
    if panel:
        args = ["--panel-target", "branch", "local" if bootstrap == "repair" else "main",
                new, "auto" if bootstrap == "current" else bootstrap, "d"*32]
    result = subprocess.run(["bash", str(live / "install.sh"), *args],
                            cwd=live, env=env, capture_output=True, text=True, timeout=20)
    log = (tmp_path / "log").read_text()
    assert (result.returncode == 0) == (failure == "none"), result.stdout + result.stderr
    times = [line for line in log.splitlines() if line.startswith("[FAIPCO-TIME]")]
    assert times and all(re.search(r" seconds=\d+\.\d{2}$", line) for line in times), log
    assert not any("fixture" in line or "sentinel" in line for line in times)
    assert log.count("[FAIPCO-RESULT]") == 1
    from app.services.update_service import install_report
    if panel:
        assert log.count("[FAIPCO-RUN] begin " + "d"*32) == 1
        assert log.count("[FAIPCO-RUN] end " + "d"*32) == 1
    report = install_report(log)
    assert report and log.count("[FAIPCO-REPORT]") == 1, log[-1200:]
    assert report["kind"] == ("failed" if failure != "none" else
                              {"force": "forced", "repair": "repaired"}.get(bootstrap, "updated"))
    assert report["exit"] == str(result.returncode)
    if report["phase"] == "verification":
        assert report["activation"] == "activated"
        assert ("Frontend switched, but final checks" in result.stdout) == (failure != "none")
    elif failure in ("npm", "build", "migration", "credentials", "disk"):
        assert report["activation"] == "skipped"
    assert report["seconds"] == times[-1].split("seconds=")[1]
    assert ("broadcast" in report["warnings"]) == (bootstrap == "broadcast_warning")
    assert "fixture" not in str(report) and "sentinel" not in str(report)
    if failure == "none":
        assert report["node"] == "clean" and report["build"] == "validated"
        assert report["ready"] != "na" and report["target"] == new
    elif failure == "npm":
        assert report["node"] == "attempted" and report["part"] == "npm_ci"
        assert report["build"] == report["restart"] == "skipped"
    assert "Asset usage report incomplete" not in log and "asset_usage" not in log
    scope = "target_only" if bootstrap == "previous" else "full"
    status = "ok" if failure == "none" else "failed"
    assert sum(" total " in line for line in times) == 1
    assert f"total scope={scope} status={status}" in times[-1]
    if failure == "none":
        step = "5b_frontend" if bootstrap == "delayed_build" else "2_frontend"
        for label in ("1_prerequisites", step, "3_backend", "4_environment", "5_preflight",
                      "6_migrations", "7_services", "8_security", "activation", "finalization"):
            assert sum(f"step={label} status=ok" in line for line in times) == 1
        for part in ("npm_ci", "vite_pwa", "validate_assets", "health", "activate_assets",
                     "branding", "verify_release", "release_event"):
            assert sum(f"part={part} status=" in line for line in times) == 1
        assert "detail=restart_to_api_ready status=ok" in log
        assert ("part=release_event status=warning" in log) == (bootstrap == "broadcast_warning")
        assert ("step=handoff status=ok" in log) == (scope == "full" and bootstrap != "repair")
        if bootstrap == "delayed_build":
            assert "VAPID_PUBLIC_KEY=fixture-public" in config.read_text()
        assert "fixture-private" not in log
        if scope == "full":
            durations = [round(float(line.split("seconds=")[1])*100) for line in times if " part=" not in line]
            assert sum(durations[:-1]) == durations[-1]
    else:
        expected = dict(credentials="part=credentials_before", api="part=health",
                        inactive="part=services_before", proxy="part=services_before", worker="part=services_after",
                        disk="part=disk_before", npm="part=npm_ci", build="part=vite_pwa",
                        invalid="part=validate_assets", migration="step=6_migrations", served="part=verify_release")
        assert expected[failure] + " status=failed" in log
    assert ("updated successfully" in log) == (failure == "none")
    assert "DB_CREDENTIALS_ENCRYPTION_KEY=sentinel" in config.read_text()
    assert not list((live / "frontend/releases/.faipco-build").glob("*"))
    assert not list((live / "frontend/releases").glob(".source.*"))
    if failure in ("credentials", "disk", "npm", "build", "invalid"):
        assert not (tmp_path / "trace").exists()
        assert git("-C", str(live), "rev-parse", "HEAD") == old
        assert config.read_text() == original
        assert "phase=" + {"disk":"disk_check", "credentials":"credentials"}.get(failure,"frontend_build") in log
        assert not list((live / "frontend/releases").glob(".staging.*"))
        assert (live / "frontend/dist/index.html").read_text() == "live"
    else:
        assert git("-C", str(live), "rev-parse", "HEAD") == new
        if bootstrap == "repair":
            assert not (tmp_path / "trace").exists()
            assert config.read_text() == original
        else:
            assert (tmp_path / "trace").read_text() == "migration\n"
        assert ("APP_COMMIT=" + (old if failure == "migration" else new)) in config.read_text()
        if failure != "none":
            pre_switch = failure in ("api", "proxy", "inactive")
            assert "phase=" + ("migration" if failure == "migration" else "activation" if pre_switch else "verification") in log
            if pre_switch:
                assert (live / "frontend/dist/index.html").read_text() == "live"
            if failure == "worker":
                assert "part=release_event" not in log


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


def test_timing_degrades_without_proc_and_never_runs_asset_inventory():
    source = (ROOT / "install.sh").read_text()
    assert "--asset-summary" not in source and "--asset-report" not in source
    timers = source[source.index('TIMING_STEP=""'):source.index("# If any command fails")]
    sample = timers.replace("/proc/uptime", "/nonexistent-faipco-clock")
    output = subprocess.check_output(
        ["bash", "-euc", sample + "\ntiming start; timing step sample; timing finish"], text=True
    )
    assert "total scope=full status=ok seconds=unavailable" in output


def test_timing_exact_durations_and_failed_scope():
    source = (ROOT / "install.sh").read_text()
    timers = source[source.index('TIMING_STEP=""'):source.index("# If any command fails")]
    sample = timers + """
timing_read(){ TIMING_NOW=$ticks; }
ticks=1200
timing start
ticks=1305
timing step build
timing part npm
ticks=2350
timing finish "" failed
"""
    output = subprocess.check_output(["bash", "-euc", sample], text=True)
    assert "step=bootstrap status=ok seconds=1.05" in output
    assert "step=build part=npm status=failed seconds=10.45" in output
    assert "total scope=full status=failed seconds=11.50" in output
