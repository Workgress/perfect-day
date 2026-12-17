import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.core.errors import AppError
from app.modules.calendar_integrations.credentials import CalendarCredentialCipher


def test_calendar_credentials_use_a_dedicated_optional_key() -> None:
    assert Settings(_env_file=None, calendar_credentials_key="").calendar_credentials_key is None
    with pytest.raises(ValidationError, match="CALENDAR_CREDENTIALS_KEY"):
        Settings(_env_file=None, calendar_credentials_key="invalid-credential-key")
    key = Fernet.generate_key().decode("ascii")
    settings = Settings(_env_file=None, calendar_credentials_key=key)
    assert settings.calendar_credentials_key is not None
    assert settings.calendar_credentials_key.get_secret_value() == key
    assert key not in repr(settings)


def test_calendar_credentials_can_only_be_read_for_the_original_connection() -> None:
    key = SecretStr(Fernet.generate_key().decode("ascii"))
    cipher = CalendarCredentialCipher(key)
    credentials = {"password": SecretStr("calendar-app-password-123")}
    owner = ("user-id", "yandex", "account-id")
    encrypted = cipher.encrypt(owner, credentials)
    assert b"calendar-app-password-123" not in encrypted
    assert cipher.decrypt(owner, encrypted) == credentials

    for changed_owner, changed_cipher, changed_token in (
        (("another-user-id", "yandex", "account-id"), cipher, encrypted),
        (("user-id", "google", "account-id"), cipher, encrypted),
        (("user-id", "yandex", "another-account-id"), cipher, encrypted),
        (owner, CalendarCredentialCipher(SecretStr(Fernet.generate_key().decode())), encrypted),
        (owner, cipher, encrypted[:-12]),
    ):
        with pytest.raises(AppError) as error:
            changed_cipher.decrypt(changed_owner, changed_token)
        assert error.value.body.code == "CALENDAR_RECONNECT_REQUIRED"
