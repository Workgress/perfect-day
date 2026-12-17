import json
from collections.abc import Mapping

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr, TypeAdapter

from app.core.errors import AppError

type CredentialOwner = tuple[str, str, str]
_SECRETS = TypeAdapter(dict[str, SecretStr])


class CalendarCredentialCipher:
    def __init__(self, key: SecretStr) -> None:
        self._fernet = Fernet(key.get_secret_value())

    def encrypt(self, owner: CredentialOwner, credentials: Mapping[str, SecretStr]) -> bytes:
        payload = {
            "owner": owner,
            "credentials": {
                name: secret.get_secret_value() for name, secret in credentials.items()
            },
        }
        return self._fernet.encrypt(json.dumps(payload).encode("utf-8"))

    def decrypt(self, owner: CredentialOwner, encrypted: bytes) -> dict[str, SecretStr]:
        try:
            payload = json.loads(self._fernet.decrypt(encrypted))
            if not isinstance(payload, dict) or payload.get("owner") != list(owner):
                raise ValueError("Invalid calendar credential owner")
            return _SECRETS.validate_python(payload.get("credentials"))
        except (InvalidToken, ValueError):
            raise AppError(
                409, "CALENDAR_RECONNECT_REQUIRED", "Переподключите календарь."
            ) from None
