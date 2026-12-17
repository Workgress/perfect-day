from pydantic import BaseModel, ConfigDict, SecretStr

from app.core.errors import AppError
from app.core.security import hash_token
from app.modules.auth.oauth_provider import OAuthProvider
from app.modules.auth.oauth_state import COMPLETION_TTL, OAuthLinkContext, OAuthStateStore
from app.modules.calendar_integrations.credentials import CalendarCredentialCipher


class GoogleCalendarExchange(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    code: SecretStr
    verifier: SecretStr
    nonce: SecretStr


class GoogleCalendarOAuthStore(OAuthStateStore):
    @staticmethod
    def key(provider: OAuthProvider, kind: str, token: str) -> str:
        return f"pd:calendar:oauth:{provider}:{kind}:{hash_token(token)}"

    @staticmethod
    def invalid() -> AppError:
        return AppError(
            400,
            "CALENDAR_OAUTH_OPERATION_INVALID",
            "Запрос подключения недействителен или устарел.",
        )

    async def issue_exchange(
        self,
        binding: str,
        link: OAuthLinkContext,
        exchange: GoogleCalendarExchange,
        cipher: CalendarCredentialCipher,
    ) -> str:
        context = (str(link.user_id), "google-calendar-oauth", str(link.session_id))
        sealed = cipher.encrypt(context, dict(exchange)).decode("ascii")
        return await self._save(
            "google", "exchange", self._session_binding(binding, link), sealed, COMPLETION_TTL
        )

    async def consume_exchange(
        self,
        completion: str,
        binding: str | None,
        link: OAuthLinkContext,
        cipher: CalendarCredentialCipher,
    ) -> GoogleCalendarExchange:
        sealed = await self._consume(
            "google",
            "exchange",
            completion,
            self._session_binding(binding, link) if binding and len(binding) <= 256 else None,
        )
        context = (str(link.user_id), "google-calendar-oauth", str(link.session_id))
        try:
            return GoogleCalendarExchange.model_validate(
                cipher.decrypt(context, sealed.encode("ascii"))
            )
        except (AppError, ValueError):
            raise self.invalid() from None

    @staticmethod
    def _session_binding(binding: str, link: OAuthLinkContext) -> str:
        return f"{hash_token(binding)}:{link.user_id}:{link.session_id}"
