"""Use a disposable local TLS endpoint and a simulated Certbot outcome."""
import os
import socket
import ssl
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def certificate(directory, host, days):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=30)).not_valid_after(now + timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
            .sign(key, hashes.SHA256()))
    directory.mkdir()
    (directory / "fullchain.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (directory / "privkey.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


@pytest.mark.parametrize("case", ["not_due", "due_offline", "wrong_name", "expired",
                                  "different_leaf", "bad_key", "new_site", "untrusted"])
def test_direct_tls_on_update(tmp_path, case):
    domain = "portal.example.test"
    disk, other = tmp_path / "disk", tmp_path / "other"
    days = {"expired": -1, "not_due": 80}.get(case, 4)
    certificate(disk, "other.example.test" if case == "wrong_name" else domain, days)
    certificate(other, domain, 4)
    served = other if case == "different_leaf" else disk
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(served / "fullchain.pem", served / "privkey.pem")
    if case == "bad_key":
        (disk / "privkey.pem").write_bytes((other / "privkey.pem").read_bytes())
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend/.env").write_text("APP_VERSION=old")
    (tmp_path / "state").write_text("new.example.test" if case == "new_site" else domain)
    script = (Path(__file__).resolve().parents[2] / "install.sh").read_text()
    functions = script[script.index("request_ssl_certificate() ("):script.index("prepare_direct_ssl() {")]
    functions = functions.replace("/usr/bin/certbot certonly", "fake_certbot certonly")
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.settimeout(0.1)
    port = listener.getsockname()[1]
    functions = functions.replace('("127.0.0.1", 443)', f'("127.0.0.1", {port})')
    done = threading.Event()
    def serve():
        while not done.is_set():
            try:
                raw, _ = listener.accept()
                with raw, context.wrap_socket(raw, server_side=True):
                    pass
            except OSError:
                continue
    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    env = dict(os.environ, DOMAIN=domain, SSL_STATE=str(tmp_path / "state"), INSTALL_DIR=str(tmp_path),
               ACME_ROOT=str(tmp_path), cert_dir=str(disk), CASE=case,
               SSL_CERT_FILE=str((other if case == "untrusted" else served) / "fullchain.pem"))
    try:
        result = subprocess.run(["bash", "-c", """set -euo pipefail
warn() { echo "$*"; }
err() { echo "$*" >&2; }
fake_certbot() { [[ "$CASE" == not_due ]]; }
""" + functions + "\nensure_ssl_certificate\necho CONTINUED"], capture_output=True,
                                text=True, timeout=10, cwd=tmp_path, env=env)
    finally:
        done.set()
        thread.join(timeout=2)
        listener.close()
    assert (result.returncode == 0) == (case in ("not_due", "due_offline")), result.stderr
    assert ("RENEWAL_FAILED" in result.stdout) == (case == "due_offline")
    assert ("CONTINUED" in result.stdout) == (case in ("not_due", "due_offline"))
