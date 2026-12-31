"""Offline r28 installer checks. Only isolated repos and fake system services."""

from pathlib import Path
import importlib.util
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
INSTALL = (ROOT / "install.sh").read_text()
SPEC = importlib.util.spec_from_file_location("install_state", ROOT / "scripts/install_state.py")
state = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(state)


def test_dependency_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "BASE", tmp_path / "private")
    monkeypatch.setattr(state, "command", lambda *a: "24.0")
    monkeypatch.setattr(
        state.shutil, "disk_usage", lambda *args: shutil._ntuple_diskusage(9 * 1024**3, 1, 8 * 1024**3)
    )

    def stage(name):
        p = tmp_path / "frontend/releases/.faipco-build" / (".source." + name) / "frontend"
        p.mkdir(parents=True)
        for f in ("package.json", "package-lock.json"):
            shutil.copy(ROOT / "frontend" / f, p)
        return p

    a, b, c = map(stage, ["12345678", "abcdefgh", "zzzzzzzz"])
    mods = a / "node_modules"
    mods.mkdir()
    (mods / ".package-lock.json").write_text("{}")
    (mods / "fixture").write_text("approved")
    state.node_cache(tmp_path, a, True)
    state.node_cache(tmp_path, b, False)
    assert (b / "node_modules/fixture").read_text() == "approved"
    with pytest.raises(ValueError):
        state.node_cache(tmp_path, b, False)
    for name in ["package-lock.json", "package.json"]:
        p = c / name
        p.write_text(p.read_text() + " ")
        with pytest.raises(ValueError):
            state.node_cache(tmp_path, c, False)
        shutil.copy(a / name, p)
    with monkeypatch.context() as m:
        m.setattr(state, "command", lambda *a: "25.0")
        with pytest.raises(ValueError):
            state.node_cache(tmp_path, c, False)
    (state.state_path(tmp_path) / "modules.tar").write_bytes(b"bad")
    with pytest.raises(ValueError):
        state.node_cache(tmp_path, c, False)
    assert not (c / "node_modules").exists()
    state.BASE.chmod(0o755)
    with pytest.raises(ValueError):
        state.node_cache(tmp_path, c, True)


@pytest.fixture
def deployed(tmp_path):
    live = tmp_path / "live"
    origin = tmp_path / "origin"
    home = tmp_path / "fake"
    home.mkdir()
    origin.mkdir()
    env = dict(
        os.environ,
        HOME=str(home),
        GIT_CONFIG_GLOBAL=str(home / "gitconfig"),
        FAIPCO_INSTALL_DIR=str(live),
        FAIPCO_UPDATE_CHANNEL="branch",
        TRACE=str(tmp_path / "trace"),
        TEST_ROOT=str(tmp_path),
    )

    def git(path, *args):
        return subprocess.check_output(["git", "-C", path, *args], text=True, env=env).strip()

    git(origin, "init", "-q", "-b", "main")
    git(origin, "config", "user.name", "Local")
    git(origin, "config", "user.email", "test@example.invalid")
    (origin / "backend").mkdir()
    (origin / "backend/requirements.txt").write_text("one==1")
    (origin / "backend/app").mkdir()
    (origin / "backend/app/main.py").write_text("")
    (origin / "frontend").mkdir()
    (origin / "frontend/package.json").write_text("{}")
    (origin / "frontend/package-lock.json").write_text('{"packages":{"":{}}}')
    (origin / "scripts").mkdir()
    shutil.copy(ROOT / "scripts/activate_frontend_release.py", origin / "scripts")
    cfg = tmp_path / "config"
    cfg.write_text("v1")
    helper = (
        (ROOT / "scripts/install_state.py")
        .read_text()
        .replace("/var/lib/faipco-installer", str(tmp_path / "state"))
    )
    helper = helper.replace("def sha(data):", f"CONFIG=({str(cfg)!r},)\ndef sha(data):")
    helper = helper.replace("def command(*args):", 'def command(*args):\n    return "synthetic"')
    (origin / "scripts/install_state.py").write_text(helper)
    script = INSTALL.replace("/run/faipco-panel-check", str(tmp_path / "receipt")).replace("chgrp www-data", "true").replace("/run/lock", str(tmp_path)).replace(
        "/var/log/faipco-install.log", str(tmp_path / "log")
    )
    script = script.replace(
        'main "$@"',
        r"""
require_root(){ :; }
check_install_space(){ :; }
resolve_ssl_mode(){ :; }
resolve_target(){ echo "main $(git -C "$INSTALL_DIR" rev-parse HEAD)"; }
packages_ready(){ [[ "${FAULT:-}" != packages ]]; }
python_dependencies_ok(){ [[ "${FAULT:-}" != python ]]; }
schema_ready(){ [[ "${FAULT:-}" != db ]]; }
guard_credentials(){ [[ "${FAULT:-}" != key ]]; }
systemctl(){
  if [[ "$1" == start ]]; then echo "start $2" >> "$TRACE"; touch "$TEST_ROOT/started"; return; fi
  [[ "$1" == is-active && ( "${!#}" != faipco-backend || ! -e "$TEST_ROOT/offline" || -f "$TEST_ROOT/started" ) ]]
}
curl(){
  case "${!#}" in
    */api/health) if [[ "${FAULT:-}" == api ]]; then echo '<html>'; else echo '{"status":"ok"}'; fi ;;
    */sw.js) cat "$INSTALL_DIR/frontend/dist/sw.js" ;;
    */api/v1/system/version) if [[ "${FAULT:-}" == running ]]; then echo '{}'; else printf '{"commit":"%s","running_commit":"%s"}' "$TARGET_SHA" "$TARGET_SHA"; fi ;;
    */version.json) if [[ "${FAULT:-}" == served ]]; then echo '{"build":"stale"}'; else echo '{"build":"7"}'; fi ;;
    *) return 7 ;;
  esac
}
sleep(){ :; }
# The separate staging suite runs through the remaining real build/activation flow.
ensure_swap(){ echo full >> "$TRACE"; return 83; }
main "$@"
""",
    )
    (origin / "install.sh").write_text(script)
    git(origin, "add", ".")
    git(origin, "commit", "-qm", "fixture")
    git(origin, "clone", "-q", str(origin), str(live))
    head = git(live, "rev-parse", "HEAD")
    (live / "backend/.env").write_text(
        f"UPDATE_CHANNEL=branch\nUPDATE_BRANCH=main\nAPP_VERSION=untagged\nAPP_COMMIT={head}\nVAPID_PUBLIC_KEY=mock\nSECRET_KEY=never_echo_private\n"
    )
    (live / "backend/.venv/bin").mkdir(parents=True)
    (live / "backend/.venv/bin/python").symlink_to(sys.executable)
    release = live / "frontend/releases/build-7"
    (release / "assets").mkdir(parents=True)
    (release / "assets/a.js").write_text("js")
    (release / "sw.js").write_text("w" * 300)
    (release / "index.html").write_text('<script src="/assets/a.js"></script>')
    (release / "version.json").write_text('{"build":"7"}')
    (release / "deployment.json").write_text(json.dumps({"commit": head}))
    (live / "frontend/dist").symlink_to(release)
    inv = live / "frontend/releases/.asset-manifests"
    inv.mkdir()
    (inv / "build-7.json").write_text('{"build":"7","original":["a.js"]}')
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            live / "scripts/install_state.py",
            "record",
            live,
            head,
            "branch",
            "main",
        ],
        env=env,
        check=True,
    )

    def run(*args, fault="", ok=True):
        result = subprocess.run(
            ["bash", live / "install.sh", *args],
            cwd=live,
            env=dict(env, FAULT=fault),
            text=True,
            capture_output=True,
            timeout=20,
        )
        output = result.stdout + result.stderr
        assert "never_echo_private" not in output
        assert (result.returncode == 0) == ok, output
        return output

    return live, head, run


def test_local_checks_and_repair(deployed, tmp_path):
    live, head, run = deployed

    def snapshot():
        return {
            p.relative_to(tmp_path): (p.stat().st_mtime_ns, p.stat().st_size)
            for p in tmp_path.rglob("*")
            if p.is_file()
        }

    before = snapshot()
    assert "mode=check status=healthy" in run("--check")
    for fault in ("db", "key", "api", "served", "running", "packages", "python"):
        run("--check", fault=fault, ok=False)
    assert before == snapshot()
    assert "action=unchanged" in run("--repair")
    (tmp_path / "offline").touch()
    run("--check", ok=False)
    assert "action=service_recovered" in run("--repair")
    from app.services.update_service import install_report
    report = install_report((tmp_path / "log").read_text())
    assert report["kind"] == "recovered" and report["started"] == "faipco-backend"
    assert report["restart"] == "skipped"
    assert (tmp_path / "trace").read_text() == "start faipco-backend\n"
    run("--repair", fault="db", ok=False)
    run("--repair", fault="key", ok=False)
    assert (tmp_path / "trace").read_text() == "start faipco-backend\n"
    assert (live / "backend/.env").stat().st_mtime_ns == before[Path("live/backend/.env")][0]


def test_auto_and_panel(deployed, tmp_path):
    live, head, run = deployed
    for args in [(), ("--auto",), ("--panel-target", "branch", "main", head)]:
        output = run(*args)
        assert "action=unchanged" in output and "no installation needed" in output
        from app.services.update_service import install_report
        report = install_report((tmp_path / "log").read_text())
        assert report["previous"] == report["target"] == head
        assert report["kind"] == "unchanged" and report["warnings"] == []
    assert (tmp_path / "log").read_text().count("[FAIPCO-RESULT] FAIPCO Portal updated successfully") == 3
    assert not (tmp_path / "trace").exists()
    run("--force", ok=False)
    assert (tmp_path / "trace").read_text() == "full\n"
    # Simulated failed forced installation must invalidate the previous shortcut.
    run("--auto", ok=False)
    assert (tmp_path / "trace").read_text() == "full\nfull\n"


@pytest.mark.parametrize(
    "path",
    ["frontend/dist/sw.js", "frontend/dist/assets/a.js", "backend/.env", "backend/.venv/bad", "../config"],
)
def test_drift_never_skips(path, deployed, tmp_path):
    live, head, run = deployed
    with (live / path).open("a") as f:
        f.write("changed")
    run("--check", ok=False)
    run("--auto", ok=False)
    assert (tmp_path / "trace").read_text() == "full\n"


def test_reject_invalid_or_dirty(deployed, tmp_path):
    live, head, run = deployed
    run("--force", "--check", ok=False)
    run("--repair", "--branch", "other", ok=False)
    run("--panel-target", "branch", "main", head, "--force", ok=False)
    assert not (tmp_path / "log").exists()
    (live / "backend/requirements.txt").write_text("changed")
    for mode in ("--check", "--repair", "--auto"):
        run(mode, ok=False)
    assert not (tmp_path / "trace").exists()


def test_receipt_requires_complete_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "BASE", tmp_path / "root-state")
    backend = tmp_path / "backend"
    binary = backend / ".venv/bin"
    binary.mkdir(parents=True)
    (binary / "python").symlink_to(sys.executable)
    (backend / "requirements.txt").write_text("example==1")
    (binary / "fixture").write_text("clean")
    evidence = state.state_path(tmp_path, True) / "active.json"
    state.write_json(evidence, {"python": state.python_state(tmp_path)})
    state.run("python", tmp_path)
    (binary / "fixture").write_text("broken")
    with pytest.raises(SystemExit) as exc:
        state.run("python", tmp_path)
    assert exc.value.code == 3
    (backend / "requirements.txt").write_text("example==2")
    with pytest.raises(ValueError):
        state.run("python", tmp_path)


def test_matching_commit_with_new_version_tag(deployed, tmp_path):
    live, head, run = deployed
    subprocess.run(["git", "-C", live, "tag", "v3.0.0", head], check=True)
    run("--auto", ok=False)
    assert (tmp_path / "trace").read_text() == "full\n"

def test_panel_modes_locked_to_local_release(deployed, tmp_path):
    from app.services.update_service import install_report
    live, head, run = deployed
    base = ("--panel-target", "branch", "local", head)
    ident = "a" * 32
    env = (live / "backend/.env").read_bytes()
    run(*base, "check", ident)
    check = tmp_path / "receipt"
    assert install_report(check.read_text())["kind"] == "checked"
    assert not (tmp_path / "log").exists()
    assert not (tmp_path / "trace").exists()
    run(*base, "check", "b"*32, fault="api", ok=False)
    assert install_report(check.read_text())["kind"] == "failed"
    assert not (tmp_path / "log").exists()
    for args in (("bad", ident), ("force", "oops"), ("force", ident, "--ssl")):
        run(*base, *args, ok=False)
    run(*base[:-1], "0"*40, "repair", ident, ok=False)
    assert not (tmp_path / "trace").exists()
    (tmp_path / "offline").touch()
    run(*base, "repair", "c"*32)
    assert (tmp_path / "trace").read_text() == "start faipco-backend\n"
    assert install_report((tmp_path / "log").read_text())["kind"] == "recovered"
    run("--panel-target", "branch", "main", head, "auto", "d"*32)
    log = (tmp_path / "log").read_text()
    assert "[FAIPCO-RUN] end " + "d"*32 in log
    assert install_report(log)["kind"] == "unchanged"
    assert env == (live / "backend/.env").read_bytes()
