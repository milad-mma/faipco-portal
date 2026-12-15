import ftplib
import ssl
from unittest.mock import patch

import pytest

from app.services import remote_backup_service as remote


@pytest.mark.asyncio
@pytest.mark.parametrize("tls,step,error,reason", [
    (False, "connect", ConnectionRefusedError("refused"), "refused"),
    (True, "connect", TimeoutError("timed out"), "timed out"),
    (False, "login", ftplib.error_perm("530 rejected private-test-value"), "530"),
    (True, "login", ssl.SSLError("handshake failed"), "handshake failed"),
    (True, "prot_p", ftplib.error_perm("534 denied"), "534"),
    (False, "login", EOFError(), "EOFError"),
])
async def test_ftp_endpoint_reports_failure(tls, step, error, reason):
    from fastapi import HTTPException
    from app.api.v1.endpoints.backup import test_ftp
    from app.schemas.backup import FtpTestConnectionIn

    payload = FtpTestConnectionIn(host="example.invalid", username="test",
                                  password="private-test-value", use_tls=tls)
    with patch.object(ftplib, "FTP_TLS" if tls else "FTP") as client:
        ftp = client.return_value
        getattr(ftp, step).side_effect = error
        ftp.close.side_effect = OSError("secondary close failure")
        with pytest.raises(HTTPException) as exc:
            await test_ftp(payload, db=None, _user=object())
        assert exc.value.status_code == 400
        assert reason in exc.value.detail and "private-test-value" not in exc.value.detail
        assert exc.value.__context__.__cause__ is error
        ftp.close.assert_called_once()
        ftp.nlst.assert_not_called()


@pytest.mark.parametrize("tls", [True, False])
def test_upload_still_works_and_reports_connection_errors(tmp_path, tls):
    path = tmp_path / "example.zip"
    path.write_bytes(b"test")
    opts = dict(host="example.invalid", port=21, username="test", password="secret",
                path=None, use_tls=tls)
    with patch.object(ftplib, "FTP_TLS" if tls else "FTP") as client:
        ftp = client.return_value
        remote.upload_to_ftp(path, path.name, **opts)
        assert ftp.prot_p.call_count == int(tls)
        ftp.storbinary.assert_called_once()
        ftp.quit.assert_called_once()
        ftp.connect.side_effect = TimeoutError("timeout")
        with pytest.raises(remote.RemoteBackupError, match="timeout"):
            remote.upload_to_ftp(path, path.name, **opts)
        ftp.storbinary.assert_called_once()
