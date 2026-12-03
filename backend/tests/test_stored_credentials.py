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


def test_recovery_uses_matching_ciphertext_and_rolls_back_partial_repairs():
    from app.core.stored_credentials import export_bundle, destination_map, apply_credentials

    source = Fernet.generate_key().decode()
    target = Fernet.generate_key().decode()
    password = "example archive password"
    old = Fernet(source).encrypt(b"original").decode()
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("ATTACH DATABASE ':memory:' AS public")
        conn.exec_driver_sql("CREATE TABLE public.sms_settings (api_key_encrypted TEXT)")
        insert = text("INSERT INTO public.sms_settings VALUES (:v)")
        conn.execute(insert, {"v": old})
        bundle = export_bundle(conn, source, password)
        with pytest.raises(CredentialMismatch):
            destination_map(bundle, "wrong password", target)
        replacements = destination_map(bundle, password, target)
        conn.execute(insert, {"v": Fernet(source).encrypt(b"different").decode()})
    with pytest.raises(CredentialMismatch), engine.begin() as conn:
        apply_credentials(conn, target, replacements)
    with engine.begin() as conn:
        assert conn.scalar(text("SELECT count(*) FROM public.sms_settings WHERE api_key_encrypted=:v"), {"v": old}) == 1
        conn.execute(text("DELETE FROM public.sms_settings WHERE api_key_encrypted<>:v"), {"v": old})
        assert apply_credentials(conn, target, replacements) == 1
        assert apply_credentials(conn, target, replacements) == 0
        restored = conn.scalar(text("SELECT api_key_encrypted FROM public.sms_settings"))
        assert Fernet(target).decrypt(restored.encode()) == b"original"


def test_passwordless_bundle_is_portable_without_source_installation_key():
    from app.core.stored_credentials import apply_credentials, destination_map, export_bundle

    source = Fernet.generate_key().decode()
    target = Fernet.generate_key().decode()
    token = Fernet(source).encrypt(b"saved sms credential").decode()
    with create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql("ATTACH DATABASE ':memory:' AS public")
        conn.exec_driver_sql("CREATE TABLE public.sms_settings (api_key_encrypted TEXT)")
        conn.execute(text("INSERT INTO public.sms_settings VALUES (:token)"), {"token": token})
        bundle = export_bundle(conn, source, None)
        assert source not in str(bundle)
        assert apply_credentials(conn, source, destination_map(bundle, None, source)) == 0
        assert apply_credentials(conn, target, destination_map(bundle, None, target)) == 1
        saved = conn.scalar(text("SELECT api_key_encrypted FROM public.sms_settings"))
        assert Fernet(target).decrypt(saved.encode()) == b"saved sms credential"


@pytest.mark.parametrize("password", [None, "example archive password"])
def test_archive_keeps_unreadable_source_token_and_transfers_readable_credentials(password):
    from app.core.stored_credentials import apply_credentials, destination_map, export_bundle

    source = Fernet.generate_key().decode()
    target = Fernet.generate_key().decode()
    invalid = Fernet(Fernet.generate_key()).encrypt(b"previous key").decode()
    valid = Fernet(source).encrypt(b"valid").decode()
    with create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql("ATTACH DATABASE ':memory:' AS public")
        conn.exec_driver_sql("CREATE TABLE public.site_connections (id INTEGER, password_encrypted TEXT)")
        conn.execute(text("INSERT INTO public.site_connections VALUES (:id,:token)"),
                     [{"id": 1, "token": invalid}, {"id": 2, "token": valid}])
        warnings = {}
        bundle = export_bundle(conn, source, password, warnings)
        assert warnings == {"site_connections.password_encrypted": 1}
        replacements = destination_map(bundle, password, target)
        assert apply_credentials(conn, target, replacements, preserve_source_failures=True) == 1
        first, second = conn.scalars(text("SELECT password_encrypted FROM public.site_connections ORDER BY id"))
        assert first == invalid
        assert Fernet(target).decrypt(second.encode()) == b"valid"
        with pytest.raises(CredentialMismatch):
            apply_credentials(conn, target, replacements)
