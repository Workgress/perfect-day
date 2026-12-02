from datetime import UTC, datetime

from fastapi import Response

from app.core.config import Settings

REFRESH_COOKIE_NAME = "refresh_token"
OAUTH_VERIFICATION_COOKIE_NAME = "oauth_registration"


def set_oauth_verification_cookie(
    response: Response, token: str, expires_at: datetime, settings: Settings
) -> None:
    response.set_cookie(
        OAUTH_VERIFICATION_COOKIE_NAME,
        token,
        max_age=max(int((expires_at - datetime.now(UTC)).total_seconds()), 0),
        expires=expires_at,
        path=f"{settings.api_prefix}/auth",
        httponly=True,
        secure=settings.secure_refresh_cookie,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"


def clear_oauth_verification_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        OAUTH_VERIFICATION_COOKIE_NAME,
        path=f"{settings.api_prefix}/auth",
        httponly=True,
        secure=settings.secure_refresh_cookie,
        samesite="lax",
    )


def set_refresh_cookie(
    response: Response,
    token: str,
    expires_at: datetime,
    settings: Settings,
) -> None:
    max_age = max(int((expires_at - datetime.now(UTC)).total_seconds()), 0)
    response.set_cookie(
        REFRESH_COOKIE_NAME,
        token,
        max_age=max_age,
        expires=expires_at,
        path=f"{settings.api_prefix}/auth",
        secure=settings.secure_refresh_cookie,
        httponly=True,
        samesite="strict",
    )
    response.headers["Cache-Control"] = "no-store"


def clear_refresh_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        REFRESH_COOKIE_NAME,
        path=f"{settings.api_prefix}/auth",
        secure=settings.secure_refresh_cookie,
        httponly=True,
        samesite="strict",
    )
    response.headers["Cache-Control"] = "no-store"
