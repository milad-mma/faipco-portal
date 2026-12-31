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


def panel_paths(tmp_path, monkeypatch, mode="auto"):
    run = "e"*32
    cursor = tmp_path / "cursor"
    cursor.write_text(service.json.dumps([0, run, mode, SHA]))
    path = tmp_path / "log"
    monkeypatch.setattr(service, "_UPDATE_OFFSET_MARKER", cursor)
    monkeypatch.setattr(service, "_UPDATE_LOG_PATH", path)
    monkeypatch.setattr(service, "_CHECK_RECEIPT", tmp_path / "check")
    monkeypatch.setattr(service.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=b"inactive"))
    return path, run, f"[FAIPCO-RUN] begin {run} {mode} {SHA}\n", f"[FAIPCO-RUN] end {run}\n"


def test_i64_later_ssh_same_commit(tmp_path, monkeypatch):
    log, run, begin, end = panel_paths(tmp_path, monkeypatch)
    ssh = "[FAIPCO-RUN] start\nStarting FAIPCO Portal installer...\nssh only\n" + REPORT + END
    for part in ("", REPORT, REPORT + END, REPORT + REPORT + END + end,
                 REPORT + END + END + end, REPORT.replace("auto", "force") + END + end,
                 REPORT + END + end.rstrip(), REPORT.replace(SHA, "b"*40) + END + end):
        log.write_text(begin + part + ssh)
        status = service.get_update_status(run)
        assert not status["is_finished"] and status["is_unknown"], part
        assert "ssh only" not in status["log"]
        assert service.last_install_report()["kind"] == "unchanged"
    log.write_text(begin + REPORT + END + end + ssh)
    assert service.get_update_status(run)["is_finished"]
    assert service.get_update_status("f"*32)["is_unknown"]
    assert "ssh only" not in service.get_update_status(run)["log"]
    log.write_text(ssh)
    assert service.get_update_status(run)["is_unknown"]
    service._UPDATE_OFFSET_MARKER.write_text("0")
    start = "Starting FAIPCO Portal installer...\n"
    for complete in (False, True):
        log.write_text(start + (END if complete else "") + start + END)
        assert service.get_update_status()["is_finished"] is complete


def test_panel_check_receipt_is_not_history(tmp_path, monkeypatch):
    log, run, begin, end = panel_paths(tmp_path, monkeypatch, "check")
    log.write_text(REPORT + END)
    assert service.get_update_status(run)["is_unknown"]
    service._CHECK_RECEIPT.write_text(begin + REPORT.replace("unchanged auto", "checked check")
                                      + "[FAIPCO-RESULT] Local check passed\n" + end)
    assert service.get_update_status(run)["report"]["kind"] == "checked"
    assert service.last_install_report()["kind"] == "unchanged"


@pytest.mark.parametrize("mode", ["auto", "check", "repair", "force"])
def test_only_signed_approved_arguments(tmp_path, monkeypatch, mode):
    settings = SimpleNamespace(UPDATE_CHANNEL="branch", APP_COMMIT=SHA, SECRET_KEY="synthetic",
                               DB_CREDENTIALS_ENCRYPTION_KEY="key")
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    monkeypatch.setattr(service, "dotenv_values", lambda p: {"DB_CREDENTIALS_ENCRYPTION_KEY": "key"})
    monkeypatch.setattr(service, "_UPDATE_OFFSET_MARKER", tmp_path / "cursor")
    monkeypatch.setattr(service, "_UPDATE_LOG_PATH", tmp_path / "log")
    calls = []
    def launch(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(service.subprocess, "run", launch)
    target = service.local_maintenance_target() if mode in ("repair", "check") else dict(
        target_ref="main", target_commit=SHA, signature=service._signature("branch", "main", SHA))
    phrase = service.CONFIRMATIONS[mode]
    for wrong in (dict(mode="other"), dict(signature="0"*64), dict(confirm_phrase="wrong"),
                  dict(target_ref="--install-dir"), dict(target_commit="b"*40)):
        with pytest.raises(service.UpdateError):
            service.schedule_update(**{**target, "mode":mode, "confirm_phrase":phrase, **wrong})
    assert not calls
    run = service.schedule_update(phrase, **target, mode=mode)
    assert len(run) == 32 and calls[0][-6:] == ["--panel-target","branch",target["target_ref"],SHA,mode,run]


def test_unclosed_and_duplicated_panel_history(tmp_path, monkeypatch):
    log, run, begin, end = panel_paths(tmp_path, monkeypatch)
    for body in [REPORT + END, REPORT + REPORT + END + end,
                 REPORT + END.replace("updated","installed") + end]:
        log.write_text(begin + body)
        assert service.last_install_report() is None
        assert service.get_update_status(run)["is_unknown"]
    log.write_text(begin + REPORT + END + end)
    assert service.last_install_report()["kind"] == "unchanged"


@pytest.mark.asyncio
async def test_maintenance_admin_and_password(monkeypatch):
    from app.api.v1.endpoints import system
    from fastapi import HTTPException
    user = SimpleNamespace(is_superuser=False)
    calls = []
    async def verify(self, principal, secret):
        if secret != "valid":
            raise system.AuthError("invalid")
    monkeypatch.setattr(system.AuthService, "verify_current_credential", verify)
    monkeypatch.setattr(system, "schedule_update", lambda *args: calls.append(args) or "e"*32)
    async def go(mode, secret):
        return await system.apply_update(mode=mode, target_ref="main", target_commit=SHA, signature="signed",
                                         password=secret, confirm=service.CONFIRMATIONS[mode], db=None,
                                         current_user=user)
    for mode in ("force","check","repair"):
        with pytest.raises(HTTPException) as error:
            await go(mode, "valid")
        assert error.value.status_code == 403
    user.is_superuser = True
    for mode in service.CONFIRMATIONS:
        with pytest.raises(HTTPException) as error:
            await go(mode, "wrong")
        assert error.value.status_code == 401
    assert not calls
    for mode in service.CONFIRMATIONS:
        assert (await go(mode, "valid"))["run_id"] == "e"*32
    assert [call[-1] for call in calls] == list(service.CONFIRMATIONS)
