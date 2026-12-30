"""Private temporary files only. Do not configure any OS service."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

import pytest

ROOT = Path(__file__).resolve().parents[2]
INSTALL = (ROOT / "install.sh").read_text()


def run(*args, **kw):
    return subprocess.run(*args, capture_output=True, timeout=15, text=True, **kw)


def test_launcher(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    wrapper = shutil.copy(ROOT / "scripts/install-verified.sh", scripts)
    probe = tmp_path / "marker"
    content = 'echo "$FAIPCO_APPROVED_INSTALLER_SHA256 $2" > "$1"\n'
    path = tmp_path / "install.sh"
    path.write_text(content)
    approved = hashlib.sha256(content.encode()).hexdigest()
    cmd = ["bash", wrapper, approved]
    assert run(cmd + ["--check-only"]).returncode == 0
    assert run(cmd + ["--stdin", probe, "x"], input=content[:-1]).returncode != 0
    assert not probe.exists()
    assert run(cmd + ["--stdin", probe, "a b"], input=content).returncode == 0
    assert probe.read_text().strip() == approved + " a b"
    path.write_text(content + "# drift\n")
    assert run(cmd + [probe, "y"]).returncode != 0
    assert probe.read_text().strip() == approved + " a b"
    assert run(["bash", wrapper, "bad"]).returncode == 2


def test_target_hash_precedes_checkout(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", "-C", tmp_path, *args], text=True).strip()
    git("init", "-q")
    script = "# FAIPCO_TARGET_CONTEXT_V1\necho approved\n"
    (tmp_path / "install.sh").write_text(script)
    git("add", "install.sh")
    git("-c", "user.name=test", "-c", "user.email=t@example.invalid", "commit", "-qm", "approved")
    fn = INSTALL[INSTALL.index("prepare_target_installer() {"):INSTALL.index("handoff_installer() {")]
    cmd = ["bash", "-ec", fn + '\nerr(){ echo "$1"; }; INSTALL_DIR=$1; TARGET_SHA=HEAD; prepare_target_installer', "_", tmp_path]
    for content, ok in [(script, True), (script + "# changed", False)]:
        digest = hashlib.sha256(content.encode()).hexdigest()
        result = run(cmd, env=dict(os.environ, FAIPCO_APPROVED_INSTALLER_SHA256=digest))
        assert (result.returncode == 0) == ok


@pytest.mark.parametrize("phase,mb,inodes,ok", [
    ("before", 1664, 60000, True), ("before", 1663, 60000, False),
    ("before", 2000, 0, False), ("pre_schema", 320, 100, True),
    ("pre_schema", 319, 100, False),
])
def test_space_on_shared_volume(tmp_path, phase, mb, inodes, ok):
    fn = INSTALL[INSTALL.index("check_install_space() {"):INSTALL.index("ensure_swap() {")]
    cmd = fn + """
log(){ echo "$1"; }
err(){ echo "$1"; }
swapon(){ echo active; }
stat(){ if [[ $1 == -f ]]; then echo "$mb 1048576 $mock_free 500000"; else echo 123; fi; }
INSTALL_DIR="$1/missing/path"; mb=$2; mock_free=$3; check_install_space "$4"
"""
    result = run(["bash", "-euc", cmd, "_", tmp_path, str(mb), str(inodes), phase])
    assert (result.returncode == 0) == ok, result.stderr
    assert result.stdout.count("disk_check=") == 1
    assert not (tmp_path / "missing").exists()


def test_exclusion_before_logging_and_release(tmp_path):
    script = INSTALL.replace("/run/lock", str(tmp_path)).replace('main "$@"', '''
require_root(){ :; }
setup_logging(){ echo entered >> trace; }
check_install_space(){ while [[ ! -e done ]]; do sleep .02; done; exit 0; }
main "$@"
''')
    source = tmp_path / "install.sh"
    source.write_text(script)
    cmd = ["bash", source]
    first = subprocess.Popen(cmd, cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for _ in range(250):
            if (tmp_path / "trace").exists():
                break
            time.sleep(.02)
        assert (tmp_path / "trace").exists()
        other = run(cmd, cwd=tmp_path)
        assert other.returncode != 0 and "already running" in other.stderr
        assert (tmp_path / "trace").read_text() == "entered\n"
    finally:
        (tmp_path / "done").touch()
        first.communicate(timeout=5)
    assert first.returncode == 0
    assert run(cmd, cwd=tmp_path).returncode == 0


@pytest.mark.parametrize("level,expected", [("low", 0), ("high", 1), ("critical", 1), ("offline", 2)])
def test_audit_no_install_or_fix(tmp_path, level, expected):
    counts = dict.fromkeys(["info", "low", "moderate", "high", "critical"], 0)
    counts[level] = 1
    data = {"metadata": {"vulnerabilities": counts}, "vulnerabilities": {}}
    fake = tmp_path / "npm"
    fake.write_text('#!/bin/bash\necho "$@" > "$TRACE"\necho \''
                    + json.dumps(data if level != "offline" else {"error": "offline"})
                    + "'\nexit " + ("0" if expected == 0 else "1"))
    fake.chmod(0o700)
    trace = tmp_path / "trace"
    result = run(["bash", ROOT / "scripts/check.sh", "--audit"],
                 env=dict(os.environ, TRACE=str(trace), PATH=str(tmp_path) + ":" + os.environ["PATH"]))
    assert result.returncode == expected, result.stderr
    assert trace.read_text().startswith("audit --package-lock-only --include=dev --ignore-scripts")
    assert "fix" not in trace.read_text()
