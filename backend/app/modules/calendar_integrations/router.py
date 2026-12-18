from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.csrf import require_trusted_origin
from app.core.errors import AppError
from app.core.rate_limit import AuthRateLimiter
from app.core.redis import get_redis
from app.core.security import AuthContext, generate_token, get_auth_context
from app.core.time import Clock
from app.db.session import get_session
from app.modules.auth.dependencies import client_ip, get_auth_limiter
from app.modules.auth.oauth_router import OAuthAPIRoute, OAuthStartResponse, get_oauth_http_client
from app.modules.auth.oauth_state import STATE_TTL, OAuthLinkContext
from app.modules.calendar_integrations.credentials import CalendarCredentialCipher
from app.modules.calendar_integrations.google import (
    GoogleCalendarClient,
    GoogleCalendarSummary,
    google_calendar_configured,
)
from app.modules.calendar_integrations.google_oauth_state import (
    GoogleCalendarExchange,
    GoogleCalendarOAuthStore,
)
from app.modules.calendar_integrations.google_service import GoogleCalendarService
from app.modules.calendar_integrations.import_schemas import (
    CalendarImportRequest,
    CalendarImportResult,
)
from app.modules.calendar_integrations.import_service import CalendarImportService
from app.modules.calendar_integrations.models import CalendarConnection, CalendarProvider
from app.modules.calendar_integrations.repository import CalendarRepository
from app.modules.calendar_integrations.yandex import (
    YandexCalendarClient,
    YandexCalendarSummary,
    YandexCredentials,
)
from app.modules.calendar_integrations.yandex_service import YandexCalendarService
from app.modules.users.dependencies import get_clock

router = APIRouter(
    prefix="/calendar-integrations", tags=["calendar-integrations"], route_class=OAuthAPIRoute
)
GOOGLE_OAUTH_PATH = "/calendar-integrations/google/oauth"
GOOGLE_OAUTH_COOKIE = "calendar_oauth_google"
CurrentContext = Annotated[AuthContext, Depends(get_auth_context)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
ProviderHTTP = Annotated[httpx.AsyncClient, Depends(get_oauth_http_client)]


class CalendarConnectionStatus(BaseModel):
    provider: CalendarProvider
    status: Literal["not_configured", "disconnected", "connected", "needs_reconnect"]


class GoogleCalendarComplete(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    code: SecretStr = Field(min_length=1, max_length=256)


def get_repository(
    session: Annotated[AsyncSession, Depends(get_session)], settings: SettingsDep
) -> CalendarRepository:
    return CalendarRepository(session, settings.calendar_credentials_key)


def get_store(redis: Annotated[Redis, Depends(get_redis)]) -> GoogleCalendarOAuthStore:
    return GoogleCalendarOAuthStore(redis)


RepositoryDep = Annotated[CalendarRepository, Depends(get_repository)]
StoreDep = Annotated[GoogleCalendarOAuthStore, Depends(get_store)]


def get_google_service(
    repository: RepositoryDep,
    settings: SettingsDep,
    http: ProviderHTTP,
    clock: Annotated[Clock, Depends(get_clock)],
) -> GoogleCalendarService:
    return GoogleCalendarService(repository, GoogleCalendarClient.configured(settings, http), clock)


ServiceDep = Annotated[GoogleCalendarService, Depends(get_google_service)]


def get_yandex_service(
    repository: RepositoryDep,
    settings: SettingsDep,
    http: ProviderHTTP,
    clock: Annotated[Clock, Depends(get_clock)],
) -> YandexCalendarService:
    if settings.calendar_credentials_key is None:
        raise AppError(
            503, "CALENDAR_INTEGRATION_UNAVAILABLE", "Подключение Яндекс Календаря не настроено."
        )
    return YandexCalendarService(repository, YandexCalendarClient(http), clock)


YandexServiceDep = Annotated[YandexCalendarService, Depends(get_yandex_service)]


async def limit_google_oauth(
    request: Request, limiter: Annotated[AuthRateLimiter, Depends(get_auth_limiter)]
) -> None:
    await limiter.enforce("calendar-google-oauth", client_ip(request), 30, 60)


def _cipher(settings: Settings) -> CalendarCredentialCipher:
    key = settings.calendar_credentials_key
    if key is None:
        raise AppError(
            503, "CALENDAR_INTEGRATION_UNAVAILABLE", "Подключение Google Календаря не настроено."
        )
    return CalendarCredentialCipher(key)


def _status(
    provider: CalendarProvider, connection: CalendarConnection | None
) -> CalendarConnectionStatus:
    if connection is None:
        return CalendarConnectionStatus(provider=provider, status="disconnected")
    return CalendarConnectionStatus(
        provider=provider, status="needs_reconnect" if connection.needs_reconnect else "connected"
    )


@router.get("", summary="Получить состояние подключений календарей")
async def connections(
    context: CurrentContext, settings: SettingsDep, repository: RepositoryDep
) -> list[CalendarConnectionStatus]:
    async with repository.session.begin():
        saved = {item.provider: item for item in await repository.connections(context.user.id)}
    configured: dict[CalendarProvider, bool] = {
        "google": google_calendar_configured(settings),
        "yandex": settings.calendar_credentials_key is not None,
    }
    return [
        _status(provider, saved.get(provider))
        if is_configured
        else CalendarConnectionStatus(provider=provider, status="not_configured")
        for provider, is_configured in configured.items()
    ]


@router.post(
    "/google/oauth/start",
    dependencies=[Depends(require_trusted_origin), Depends(limit_google_oauth)],
    summary="Запросить доступ на чтение Google Календаря",
)
async def start_google(
    context: CurrentContext,
    response: Response,
    settings: SettingsDep,
    store: StoreDep,
    service: ServiceDep,
) -> OAuthStartResponse:
    binding = generate_token()
    link = OAuthLinkContext(user_id=context.user.id, session_id=context.session_id)
    state, operation = await store.begin("google", binding, link=link)
    response.set_cookie(
        GOOGLE_OAUTH_COOKIE,
        binding,
        max_age=STATE_TTL,
        path=f"{settings.api_prefix}{GOOGLE_OAUTH_PATH}",
        httponly=True,
        secure=settings.secure_refresh_cookie,
        samesite="lax",
    )
    return OAuthStartResponse(
        authorization_url=service.client.authorization_url(
            state, operation.verifier, operation.nonce
        )
    )


@router.get(
    "/google/oauth/callback",
    dependencies=[Depends(limit_google_oauth)],
    status_code=303,
    summary="Принять ответ Google для подключения календаря",
)
async def callback_google(
    request: Request,
    settings: SettingsDep,
    store: StoreDep,
    state: Annotated[str, Query(min_length=1, max_length=256)],
    code: Annotated[str | None, Query(min_length=1, max_length=4096)] = None,
    error: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
) -> RedirectResponse:
    cipher = _cipher(settings)
    if (code is None) == (error is None) or any(
        len(request.query_params.getlist(key)) > 1 for key in ("state", "code", "error")
    ):
        raise store.invalid()
    binding = request.cookies.get(GOOGLE_OAUTH_COOKIE)
    operation = await store.consume_state("google", state, binding)
    if error == "access_denied":
        raise AppError(
            400, "CALENDAR_OAUTH_ACCESS_DENIED", "В Google отменено подключение календаря."
        )
    if code is None or binding is None or operation.link is None:
        raise store.invalid()
    exchange = GoogleCalendarExchange(
        code=SecretStr(code),
        verifier=SecretStr(operation.verifier),
        nonce=SecretStr(operation.nonce),
    )
    ticket = await store.issue_exchange(binding, operation.link, exchange, cipher)
    return RedirectResponse(
        f"{str(settings.frontend_url).rstrip('/')}/settings#calendar_google_code={ticket}",
        status_code=303,
    )


@router.post(
    "/google/oauth/complete",
    dependencies=[Depends(require_trusted_origin), Depends(limit_google_oauth)],
    summary="Завершить подключение в исходной сессии",
)
async def complete_google(
    body: GoogleCalendarComplete,
    context: CurrentContext,
    request: Request,
    response: Response,
    settings: SettingsDep,
    store: StoreDep,
    service: ServiceDep,
) -> CalendarConnectionStatus:
    exchange = await store.consume_exchange(
        body.code.get_secret_value(),
        request.cookies.get(GOOGLE_OAUTH_COOKIE),
        OAuthLinkContext(user_id=context.user.id, session_id=context.session_id),
        _cipher(settings),
    )
    connection = await service.connect(context, exchange)
    response.delete_cookie(
        GOOGLE_OAUTH_COOKIE,
        path=f"{settings.api_prefix}{GOOGLE_OAUTH_PATH}",
        httponly=True,
        secure=settings.secure_refresh_cookie,
        samesite="lax",
    )
    return _status("google", connection)


@router.get("/google/calendars", summary="Список доступных календарей Google")
async def google_calendars(
    context: CurrentContext, service: ServiceDep
) -> list[GoogleCalendarSummary]:
    return await service.calendars(context.user.id)


@router.delete(
    "/google",
    dependencies=[Depends(require_trusted_origin)],
    status_code=204,
    summary="Удалить локальное подключение Google Календаря",
)
async def disconnect_google(context: CurrentContext, repository: RepositoryDep) -> Response:
    async with repository.session.begin():
        await repository.delete_connection(context.user.id, "google")
    return Response(status_code=204)


@router.post(
    "/yandex/connect",
    dependencies=[Depends(require_trusted_origin)],
    summary="Подключить Яндекс Календарь по паролю приложения",
)
async def connect_yandex(
    body: YandexCredentials,
    context: CurrentContext,
    service: YandexServiceDep,
    limiter: Annotated[AuthRateLimiter, Depends(get_auth_limiter)],
) -> CalendarConnectionStatus:
    await limiter.enforce("calendar-yandex-connect", str(context.user.id), 10, 60)
    return _status("yandex", await service.connect(context, body))


@router.get("/yandex/calendars", summary="Список доступных календарей Яндекса")
async def yandex_calendars(
    context: CurrentContext, service: YandexServiceDep
) -> list[YandexCalendarSummary]:
    return await service.calendars(context.user.id)


@router.delete(
    "/yandex",
    dependencies=[Depends(require_trusted_origin)],
    status_code=204,
    summary="Удалить локальное подключение Яндекс Календаря",
)
async def disconnect_yandex(context: CurrentContext, repository: RepositoryDep) -> Response:
    async with repository.session.begin():
        await repository.delete_connection(context.user.id, "yandex")
    return Response(status_code=204)


@router.post(
    "/{provider}/import",
    dependencies=[Depends(require_trusted_origin)],
    summary="Импортировать события выбранных календарей за период",
)
async def import_events(
    provider: CalendarProvider,
    body: CalendarImportRequest,
    context: CurrentContext,
    repository: RepositoryDep,
    settings: SettingsDep,
    http: ProviderHTTP,
    clock: Annotated[Clock, Depends(get_clock)],
    limiter: Annotated[AuthRateLimiter, Depends(get_auth_limiter)],
) -> CalendarImportResult:
    await limiter.enforce("calendar-import", str(context.user.id), 10, 60)
    importer = CalendarImportService(repository, clock)
    if provider == "google":
        return await importer.run(
            context, provider, get_google_service(repository, settings, http, clock), body
        )
    return await importer.run(
        context, provider, get_yandex_service(repository, settings, http, clock), body
    )
