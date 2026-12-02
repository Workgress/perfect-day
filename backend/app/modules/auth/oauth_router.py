from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from redis.asyncio import Redis

from app.core.config import Settings, get_settings
from app.core.csrf import require_trusted_origin
from app.core.private_api import PrivateAPIRoute
from app.core.rate_limit import AuthRateLimiter
from app.core.redis import get_redis
from app.core.security import AuthContext, generate_token, get_auth_context
from app.modules.auth.cookies import set_oauth_verification_cookie, set_refresh_cookie
from app.modules.auth.dependencies import client_ip, get_auth_limiter, get_auth_service
from app.modules.auth.oauth_errors import provider_response_error
from app.modules.auth.oauth_provider import OAuthClient, OAuthProvider
from app.modules.auth.oauth_state import STATE_TTL, OAuthLinkContext, OAuthStateStore
from app.modules.auth.schemas import MessageResponse, TokenResponse
from app.modules.auth.service import AuthService, PendingOAuthVerification


class OAuthAPIRoute(PrivateAPIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def without_referrer(request: Request) -> Response:
            response = await handler(request)
            # Callback URLs contain provider codes even when processing fails.
            response.headers["Referrer-Policy"] = "no-referrer"
            return response

        return without_referrer


router = APIRouter(prefix="/auth/oauth", tags=["auth"], route_class=OAuthAPIRoute)


class OAuthStartResponse(BaseModel):
    authorization_url: str


class OAuthCompleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    code: SecretStr = Field(min_length=1, max_length=256)


def get_oauth_store(redis: Annotated[Redis, Depends(get_redis)]) -> OAuthStateStore:
    return OAuthStateStore(redis)


async def get_oauth_http_client() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        yield client


async def limit_oauth(
    request: Request, limiter: Annotated[AuthRateLimiter, Depends(get_auth_limiter)]
) -> None:
    await limiter.enforce("oauth", client_ip(request), 30, 60)


def cookie_name(provider: OAuthProvider) -> str:
    return f"oauth_{provider}"


@router.post(
    "/{provider}/start",
    response_model=OAuthStartResponse,
    dependencies=[Depends(require_trusted_origin), Depends(limit_oauth)],
    summary="Начать вход через Google или Яндекс",
)
async def start(
    provider: OAuthProvider,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    store: Annotated[OAuthStateStore, Depends(get_oauth_store)],
) -> OAuthStartResponse:
    return await start_operation(provider, response, settings, store)


@router.post(
    "/{provider}/link/start",
    response_model=OAuthStartResponse,
    dependencies=[Depends(require_trusted_origin), Depends(limit_oauth)],
    summary="Начать привязку провайдера к текущему аккаунту",
)
async def start_link(
    provider: OAuthProvider,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    store: Annotated[OAuthStateStore, Depends(get_oauth_store)],
    context: Annotated[AuthContext, Depends(get_auth_context)],
) -> OAuthStartResponse:
    return await start_operation(
        provider,
        response,
        settings,
        store,
        link=OAuthLinkContext(user_id=context.user.id, session_id=context.session_id),
    )


async def start_operation(
    provider: OAuthProvider,
    response: Response,
    settings: Settings,
    store: OAuthStateStore,
    *,
    link: OAuthLinkContext | None = None,
) -> OAuthStartResponse:
    client = OAuthClient.configured(provider, settings)
    binding = generate_token()
    state, operation = await store.begin(provider, binding, link=link)
    response.set_cookie(
        cookie_name(provider),
        binding,
        max_age=STATE_TTL,
        path=f"{settings.api_prefix}/auth/oauth",
        httponly=True,
        secure=settings.secure_refresh_cookie,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    return OAuthStartResponse(
        authorization_url=client.authorization_url(
            state, operation.verifier, operation.nonce, linking=link is not None
        )
    )


@router.get(
    "/{provider}/callback",
    dependencies=[Depends(limit_oauth)],
    status_code=303,
    summary="Серверный callback провайдера",
)
async def callback(
    provider: OAuthProvider,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    store: Annotated[OAuthStateStore, Depends(get_oauth_store)],
    http: Annotated[httpx.AsyncClient, Depends(get_oauth_http_client)],
    state: Annotated[str, Query(min_length=1, max_length=256)],
    code: Annotated[str | None, Query(min_length=1, max_length=4096)] = None,
    error: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
) -> RedirectResponse:
    client = OAuthClient.configured(provider, settings)
    if any(
        len(request.query_params.getlist(key)) != 1
        for key in ("state", "code", "error")
        if key in request.query_params
    ):
        raise store.invalid()
    if (code is None) == (error is None):
        raise store.invalid()
    binding = request.cookies.get(cookie_name(provider))
    operation = await store.consume_state(provider, state, binding)
    if error is not None:
        raise provider_response_error(error)
    if code is None or binding is None:
        raise store.invalid()
    identity = await client.identity(code, operation.verifier, operation.nonce, http)
    completion = await store.complete_code(provider, binding, identity, link=operation.link)
    purpose = "&purpose=link" if operation.link is not None else ""
    return RedirectResponse(
        f"{str(settings.frontend_url).rstrip('/')}/login/oauth/callback#code={completion}"
        f"&provider={provider}{purpose}",
        status_code=303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@router.post(
    "/{provider}/complete",
    response_model=TokenResponse,
    dependencies=[Depends(require_trusted_origin), Depends(limit_oauth)],
    summary="Завершить вход или создать аккаунт через провайдера",
    responses={202: {"model": MessageResponse, "description": "Требуется подтверждение email"}},
)
async def complete(
    provider: OAuthProvider,
    body: OAuthCompleteRequest,
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    store: Annotated[OAuthStateStore, Depends(get_oauth_store)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> TokenResponse | Response:
    identity = await store.consume_code(
        provider, body.code.get_secret_value(), request.cookies.get(cookie_name(provider))
    )
    verification_binding = generate_token()
    issued = await service.oauth_login(
        provider,
        identity,
        client_ip(request),
        request.headers.get("user-agent"),
        verification_binding,
    )
    if isinstance(issued, PendingOAuthVerification):
        pending = JSONResponse(
            status_code=202,
            content=MessageResponse(message="Подтвердите email по ссылке из письма").model_dump(),
        )
        set_oauth_verification_cookie(pending, verification_binding, issued.expires_at, settings)
        pending.delete_cookie(
            cookie_name(provider),
            path=f"{settings.api_prefix}/auth/oauth",
            httponly=True,
            secure=settings.secure_refresh_cookie,
            samesite="lax",
        )
        return pending
    set_refresh_cookie(response, issued.refresh_token, issued.expires_at, settings)
    response.delete_cookie(
        cookie_name(provider),
        path=f"{settings.api_prefix}/auth/oauth",
        httponly=True,
        secure=settings.secure_refresh_cookie,
        samesite="lax",
    )
    return TokenResponse(access_token=issued.access_token, expires_in=issued.expires_in)


@router.post(
    "/{provider}/link/complete",
    response_model=MessageResponse,
    dependencies=[Depends(require_trusted_origin), Depends(limit_oauth)],
    summary="Подтвердить привязку провайдера в исходной сессии",
)
async def complete_link(
    provider: OAuthProvider,
    body: OAuthCompleteRequest,
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    store: Annotated[OAuthStateStore, Depends(get_oauth_store)],
    service: Annotated[AuthService, Depends(get_auth_service)],
    context: Annotated[AuthContext, Depends(get_auth_context)],
) -> MessageResponse:
    completion = await store.consume_link_code(
        provider, body.code.get_secret_value(), request.cookies.get(cookie_name(provider))
    )
    await service.link_oauth(context, provider, completion)
    response.delete_cookie(
        cookie_name(provider),
        path=f"{settings.api_prefix}/auth/oauth",
        httponly=True,
        secure=settings.secure_refresh_cookie,
        samesite="lax",
    )
    return MessageResponse(message="Аккаунт провайдера привязан")
