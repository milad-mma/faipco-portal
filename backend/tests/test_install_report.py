"""Installer diagnostics cannot substitute for a successful systemd job."""
from types import SimpleNamespace
import subprocess
from pathlib import Path

import pytest

from app.services import update_service as service

SHA = "a" * 40
REPORT = (f"[FAIPCO-REPORT] v1 unchanged auto {SHA} {SHA} skipped skipped skipped skipped skipped "
          "skipped none na 8.13 full none prerequisites none 0 1798621000 skipped\n")
END = "[FAIPCO-RESULT] FAIPCO Portal updated successfully\n"


@pytest.mark.parametrize("record", [
    REPORT, END, REPORT + END + END, REPORT + END + "Starting FAIPCO Portal installer...\n",
    REPORT.replace("auto", "bad") + END, REPORT.replace("none prerequisites", "private prerequisites") + END,
    REPORT.replace("skipped", "reused", 1) + END, REPORT.replace(SHA, "b" * 40, 1) + END,
    REPORT.replace("none 0", "secret 0") + END, REPORT + "[FAIPCO-RESULT] Install failed at line 1 (exit code: 1). phase=activation\n",
])
def test_invalid_reports(record):
    assert service.install_report(record) is None


def test_history_and_current_are_separate(tmp_path, monkeypatch):
    log, offset = tmp_path / "log", tmp_path / "offset"
    monkeypatch.setattr(service, "_UPDATE_LOG_PATH", log)
    monkeypatch.setattr(service, "_UPDATE_OFFSET_MARKER", offset)
    assert service.last_install_report() is None
    log.write_text("x" * 90000 + "\n" + REPORT + END)
    assert service.last_install_report()["seconds"] == "8.13"
    offset.write_text(str(log.stat().st_size))
    monkeypatch.setattr(service.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=b"inactive"))
    assert service.get_update_status()["report"] is None
    with log.open("a") as out:
        out.write(REPORT + END)
    assert service.get_update_status()["report"]["kind"] == "unchanged"
    for state in (b"active", b"failed"):
        monkeypatch.setattr(service.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=state))
        status = service.get_update_status()
        assert not status["is_finished"] and status["report"] is None


@pytest.mark.parametrize("before,expected,rc", [("empty", "upgraded", 0), ("193_loan_restore", "unchanged", 0),
                                              ("broken", "skipped", 7)])
def test_existing_schema_probes(tmp_path, before, expected, rc):
    script = (Path(__file__).resolve().parents[2] / "install.sh").read_text().split('main "$@"')[0]
    (tmp_path / "backend/.venv/bin").mkdir(parents=True)
    (tmp_path / "backend/.venv/bin/activate").touch()
    script += r'''
INSTALL_DIR=$PWD
R_BEFORE=''' + before + r'''
python() {
  local rev=193_loan_restore
  if [[ "$2" == before ]]; then rev=$R_BEFORE; fi
  echo "[FAIPCO-DEPLOY] schema_$2=$rev target=193_loan_restore"
  if [[ "$rev" == broken ]]; then return 7; fi
}
alembic() { echo "migration call"; }
deactivate() { :; }
trap 'echo result=$R_DB' EXIT
run_migrations
'''
    run = subprocess.run(["bash", "-c", script], cwd=tmp_path, capture_output=True, text=True)
    assert run.returncode == rc, run.stderr
    assert "result=" + expected in run.stdout and "schema_before=" + before in run.stdout
    assert run.stdout.count("migration call") == int(not rc)
