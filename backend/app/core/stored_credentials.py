"""Read-only deployment check, compatible with databases from before each credential column existed."""
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import create_engine, inspect, select, table, column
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


def validate_credentials(connection, key):
    cipher = Fernet(key.encode())
    inspector = inspect(connection)
    available = set(inspector.get_table_names(schema="public"))
    failures = []
    for name, candidates in CREDENTIAL_COLUMNS.items():
        if name not in available:
            continue
        present = {c["name"] for c in inspector.get_columns(name, schema="public")}
        for field in candidates:
            if field not in present:
                continue
            source = table(name, column(field), schema="public")
            value_column = source.c[field]
            values = connection.scalars(select(value_column).where(value_column.is_not(None)))
            for value in values:
                if value:
                    try:
                        cipher.decrypt(value.encode())
                    except InvalidToken:
                        failures.append(f"{name}.{field}")
                        break
    if failures:
        raise CredentialMismatch(
            "کلید رمزنگاری این نصب با اطلاعات ذخیره‌شده سازگار نیست. "
            "کلید متناظر با دیتابیس را بررسی کنید. فیلدها: " + ", ".join(failures)
        )


def main():
    from app.core.config import get_settings

    settings = get_settings()
    url = make_url(settings.DATABASE_URL).set(drivername="postgresql+psycopg2")
    with create_engine(url, hide_parameters=True).connect() as connection:
        validate_credentials(connection, settings.DB_CREDENTIALS_ENCRYPTION_KEY)


if __name__ == "__main__":
    main()
