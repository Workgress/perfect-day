"""Translate provider errors without returning their descriptions or payloads."""

from app.core.errors import AppError

_CONFIGURATION_ERRORS = {
    "invalid_client",
    "unauthorized_client",
    "deleted_client",
    "redirect_uri_mismatch",
    "invalid_scope",
    "unsupported_response_type",
    "unsupported_grant_type",
    "invalid_request",
}


def oauth_error() -> AppError:
    return AppError(400, "OAUTH_PROVIDER_ERROR", "Не удалось завершить вход через провайдера")


def provider_unavailable() -> AppError:
    return AppError(503, "OAUTH_PROVIDER_UNAVAILABLE", "Провайдер временно недоступен")


def provider_response_error(error: object, *, token_exchange: bool = False) -> AppError:
    if not isinstance(error, str):
        return oauth_error()
    if error == "access_denied":
        return AppError(400, "OAUTH_ACCESS_DENIED", "Вход через провайдера отменён")
    if error in {"server_error", "temporarily_unavailable"}:
        return provider_unavailable()
    if error in _CONFIGURATION_ERRORS:
        return AppError(
            503,
            "OAUTH_CONFIGURATION_ERROR",
            "Вход через провайдера сейчас недоступен. Выберите другой способ входа",
        )
    if token_exchange and error in {"invalid_grant", "bad_verification_code"}:
        return AppError(
            400, "OAUTH_CODE_INVALID", "Код входа недействителен или устарел. Начните вход заново"
        )
    return oauth_error()
