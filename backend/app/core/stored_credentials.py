"""Transfer only the credentials in a backup, never an installation's encryption key."""
import base64
import hashlib
import json
import logging
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import create_engine, inspect, select, table, column, update
from sqlalchemy.engine import make_url

# Only values written by encrypt_secret(). Password hashes and portable backup
# public keys use different formats and must never be passed through Fernet.
CREDENTIAL_COLUMNS = {
    "site_connections": ("password_encrypted",),
    "sms_settings": ("api_key_encrypted",),
    "smtp_settings": ("password_encrypted",),
    "backup_settings": (
        "smb_password_encrypted", "ftp_password_encrypted", "sftp_password_encrypted",
        "s3_secret_key_encrypted", "archive_password_encrypted",
    ),
    "backup_keys": ("encrypted_private_key",),
}


class CredentialMismatch(RuntimeError):
    """Safe to display in the deployment log, without keys, ciphertext or passwords."""


BUNDLE_FIELD = "credential_bundle_v1"
STAGED_MAP = "credential-map.json"


def credential_warning(unavailable):
    labels = {
        "site_connections.password_encrypted": "اتصال سایت",
        "sms_settings.api_key_encrypted": "پیامک",
        "smtp_settings.password_encrypted": "ایمیل",
        "backup_settings.smb_password_encrypted": "SMB",
        "backup_settings.ftp_password_encrypted": "FTP",
        "backup_settings.sftp_password_encrypted": "SFTP",
        "backup_settings.s3_secret_key_encrypted": "S3",
        "backup_settings.archive_password_encrypted": "رمز فایل بکاپ",
        "backup_keys.encrypted_private_key": "کلید خصوصی بکاپ",
    }
    if not unavailable:
        return ""
    fields = "، ".join(f"{labels[field]} ({count})" for field, count in unavailable.items())
    return "رمزهای ناخوانا در مبدأ: " + fields + ". مقدار رمز‌شده در بکاپ حفظ شده است."


def _columns(connection):
    inspector = inspect(connection)
    available = set(inspector.get_table_names(schema="public"))
    for name, candidates in CREDENTIAL_COLUMNS.items():
        if name not in available:
            continue
        present = {c["name"] for c in inspector.get_columns(name, schema="public")}
        for field in candidates:
            if field in present:
                yield table(name, column(field), schema="public").c[field]


def _reference(col, token):
    return hashlib.sha256(f"{col.table.name}.{col.name}:{token}".encode()).hexdigest()


def _password_cipher(password, salt):
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, dklen=32,
                         maxmem=64*1024*1024)
    return Fernet(base64.urlsafe_b64encode(key))


def export_bundle(connection, key, password, unavailable=None):
    """Collect the credentials from the same DB snapshot as pg_dump."""
    cipher = Fernet(key.encode())
    entries = {}
    for col in _columns(connection):
        for token in connection.scalars(select(col).where(col.is_not(None))):
            if token:
                try:
                    entries[_reference(col, token)] = cipher.decrypt(token.encode()).decode()
                except InvalidToken:
                    field = f"{col.table.name}.{col.name}"
                    if unavailable is None:  # Standalone recovery exports are intentionally strict.
                        raise CredentialMismatch(f"رمز مبدأ قابل خواندن نیست: {field}") from None
                    unavailable[field] = unavailable.get(field, 0) + 1
                    entries[_reference(col, token)] = None  # Exact ciphertext remains in database.dump.
    payload = json.dumps(entries).encode()
    if not password:
        # In an unprotected archive possession of the file grants access to
        # these credentials. Never include the source installation's master key.
        archive_key = Fernet.generate_key()
        return {"archive_key": archive_key.decode(), "sealed": Fernet(archive_key).encrypt(payload).decode()}
    salt = os.urandom(16)
    sealed = _password_cipher(password, salt).encrypt(payload)
    return {"salt": salt.hex(), "sealed": sealed.decode()}


def destination_map(bundle, password, key):
    """Seal entries for the destination before writing any staging file."""
    try:
        if password:
            salt = bytes.fromhex(bundle["salt"])
            if len(salt) != 16:
                raise ValueError
            reader = _password_cipher(password, salt)
        else:
            reader = Fernet(bundle["archive_key"].encode())
        data = reader.decrypt(bundle["sealed"].encode())
        entries = json.loads(data)
        cipher = Fernet(key.encode())
        return {ref: None if value is None else cipher.encrypt(value.encode()).decode()
                for ref, value in entries.items()}
    except (KeyError, TypeError, ValueError, AttributeError, InvalidToken):
        raise CredentialMismatch("رمز فایل اشتباه است یا اطلاعات انتقال رمزها معتبر نیست.") from None


def apply_credentials(connection, key, replacements, *, preserve_source_failures=False):
    """Retain readable values; change only rows with an exact match to the source ciphertext."""
    cipher = Fernet(key.encode())
    failures = []
    count = 0
    for col in _columns(connection):
        for token in set(connection.scalars(select(col).where(col.is_not(None)))):
            if not token:
                continue
            try:
                cipher.decrypt(token.encode())
                continue
            except InvalidToken:
                ref = _reference(col, token)
                replacement = replacements.get(ref)
            if preserve_source_failures and ref in replacements and replacement is None:
                logging.getLogger("faipco.restore").warning(
                    "رمز در مبدأ هم ناخوانا بوده و مقدار رمز‌شدهٔ آن حفظ شد: %s.%s", col.table.name, col.name
                )
                continue
            if replacement is None:
                failures.append(f"{col.table.name}.{col.name}")
                continue
            cipher.decrypt(replacement.encode())
            changed = connection.execute(update(col.table).where(col == token).values({col: replacement}))
            count += changed.rowcount
    if failures:
        raise CredentialMismatch(
            "برای این رمزهای ذخیره‌شده، بکاپ جدید از سرور مبدأ یا اطلاعات بازیابی همان مبدأ لازم است: "
            + ", ".join(sorted(set(failures)))
        )
    return count


def validate_credentials(connection, key):
    apply_credentials(connection, key, {})


def restore_credentials(connection, key, staging):
    path = staging / STAGED_MAP
    replacements = json.loads(path.read_bytes()) if path.is_file() else {}
    return apply_credentials(connection, key, replacements, preserve_source_failures=True)


def main():
    # Older installed versions of install.sh call this exact module before checkout.
    # No-argument invocation deliberately has no credential prerequisite.
    import argparse
    from getpass import getpass
    from app.core.config import get_settings

    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--export", type=Path, metavar="FILE")
    group.add_argument("--recover", type=Path, metavar="FILE")
    args = parser.parse_args()
    if not args.export and not args.recover:
        return
    password = getpass("رمز فایل انتقال: ")
    if args.export and (len(password) < 8 or password != getpass("تکرار رمز فایل انتقال: ")):
        parser.error("یک رمز حداقل ۸ نویسه‌ای را دو بار یکسان وارد کنید.")
    settings = get_settings()
    url = make_url(settings.DATABASE_URL).set(drivername="postgresql+psycopg2")
    with create_engine(url, hide_parameters=True).begin() as connection:
        if args.export:
            bundle = export_bundle(connection, settings.DB_CREDENTIALS_ENCRYPTION_KEY, password)
            with open(args.export, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as out:
                json.dump(bundle, out)
        else:
            mapped = destination_map(json.loads(args.recover.read_bytes()), password,
                                     settings.DB_CREDENTIALS_ENCRYPTION_KEY)
            count = apply_credentials(connection, settings.DB_CREDENTIALS_ENCRYPTION_KEY, mapped)
    if args.recover:
        print(f"تعداد رمزهای بازیابی‌شده: {count}")


if __name__ == "__main__":
    main()
