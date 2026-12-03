import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text

from app.core.stored_credentials import CredentialMismatch, validate_credentials


def test_older_schema_and_mixed_keys():
    key = Fernet.generate_key()
    original = Fernet(key).encrypt(b"original").decode()
    foreign = Fernet(Fernet.generate_key()).encrypt(b"foreign").decode()
    with create_engine("sqlite://").begin() as connection:
        connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS public")
        validate_credentials(connection, key.decode())
        connection.exec_driver_sql("CREATE TABLE public.backup_settings (smb_password_encrypted TEXT)")
        insert = text("INSERT INTO public.backup_settings VALUES (:value)")
        connection.execute(insert, [{"value": None}, {"value": original}])
        validate_credentials(connection, key.decode())
        connection.execute(insert, {"value": foreign})
        with pytest.raises(CredentialMismatch) as exc:
            validate_credentials(connection, key.decode())
        assert "backup_settings.smb_password_encrypted" in str(exc.value)
        assert foreign not in str(exc.value)
        assert list(connection.scalars(text("SELECT * FROM public.backup_settings"))) == [None, original, foreign]
