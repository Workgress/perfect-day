import json
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import func, select

from app.core.security import hash_token
from app.modules.auth.models import AuthSession, ExternalIdentity
from app.modules.auth.oauth_provider import OAuthIdentity
from app.modules.auth.oauth_router import get_oauth_http_client
from app.modules.auth.oauth_state import OAuthLinkContext, OAuthStateStore
from app.modules.users.models import User
from tests.integration.test_auth import AuthAPI
from tests.integration.test_auth import alembic_config as alembic_config
from tests.integration.test_auth import auth_api as auth_api
from tests.integration.test_auth import engine as engine
from tests.integration.test_auth import migrated_url as migrated_url
from tests.integration.test_oauth import configure_provider
from tests.integration.test_sessions import bearer, device_from

pytestmark = pytest.mark.docker


async def start_operation(api: AuthAPI, provider: str, purpose: str):
    configure_provider(api, provider)
    headers = {}
    device = None
    if purpose == "link":
        assert (await api.register()).status_code == 202
        device = device_from(await api.verify(api.publisher.messages[-1][1]), api)
        headers = bearer(device)
    path = f"/api/v1/auth/oauth/{provider}/{'link/' if purpose == 'link' else ''}start"
    response = await api.client.post(path, headers=headers)
    assert response.status_code == 200
    query = parse_qs(urlsplit(response.json()["authorization_url"]).query)
    return query["state"][0], headers, device


def provider_http(api: AuthAPI, handler):
    async def dependency():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            yield client

    api.app.dependency_overrides[get_oauth_http_client] = dependency


def assert_error(response: httpx.Response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "set-cookie" not in response.headers
    assert "location" not in response.headers
    assert "private" not in response.text and "attacker" not in response.text


async def assert_unchanged(api: AuthAPI, purpose: str) -> None:
    expected = 1 if purpose == "link" else 0
    async with api.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(User)) == expected
        assert await connection.scalar(select(func.count()).select_from(AuthSession)) == expected
        assert await connection.scalar(select(func.count()).select_from(ExternalIdentity)) == 0
    tickets = [key async for key in api.redis.scan_iter("pd:auth:oauth:*:*complete:*")]
    assert tickets == []


@pytest.mark.parametrize("purpose", ["login", "link"])
@pytest.mark.parametrize("provider", ["google", "yandex"])
@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        ("access_denied", 400, "OAUTH_ACCESS_DENIED"),
        ("server_error", 503, "OAUTH_PROVIDER_UNAVAILABLE"),
        ("invalid_client", 503, "OAUTH_CONFIGURATION_ERROR"),
        ("private-unknown-error", 400, "OAUTH_PROVIDER_ERROR"),
    ],
)
async def test_callback_failure_does_not_change_authentication(
    auth_api: AuthAPI, purpose: str, provider: str, error: str, status: int, code: str
) -> None:
    state, _, _ = await start_operation(auth_api, provider, purpose)
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raise AssertionError("An error callback must not contact the provider")

    provider_http(auth_api, handler)
    response = await auth_api.client.get(
        f"/api/v1/auth/oauth/{provider}/callback",
        params={
            "state": state,
            "error": error,
            "error_description": "private-secret",
            "error_uri": "https://attacker.example",
        },
    )
    assert_error(response, status, code)
    assert response.json()["error"]["details"] == {}
    replay = await auth_api.client.get(
        f"/api/v1/auth/oauth/{provider}/callback",
        params={
            "state": state,
            "error": error,
        },
    )
    assert_error(replay, 400, "OAUTH_OPERATION_INVALID")
    assert requests == []
    await assert_unchanged(auth_api, purpose)


@pytest.mark.parametrize("purpose", ["login", "link"])
@pytest.mark.parametrize(
    ("failure", "status", "code"),
    [
        ("expired-code", 400, "OAUTH_CODE_INVALID"),
        ("bad-client", 503, "OAUTH_CONFIGURATION_ERROR"),
        ("busy", 503, "OAUTH_PROVIDER_UNAVAILABLE"),
        ("timeout", 503, "OAUTH_PROVIDER_UNAVAILABLE"),
        ("html", 400, "OAUTH_PROVIDER_ERROR"),
        ("redirect", 400, "OAUTH_PROVIDER_ERROR"),
    ],
)
async def test_token_exchange_failure_is_safe_and_not_automatically_retried(
    auth_api: AuthAPI, purpose: str, failure: str, status: int, code: str
) -> None:
    state, _, _ = await start_operation(auth_api, "yandex", purpose)
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("private-secret", request=request)
        if failure == "html":
            return httpx.Response(200, content=b"<html>private failure</html>")
        if failure == "redirect":
            return httpx.Response(302, headers={"Location": "https://attacker.example"})
        error = "invalid_grant" if failure == "expired-code" else "invalid_client"
        return httpx.Response(
            429 if failure == "busy" else 400,
            json={
                "error": error,
                "error_description": "private-secret",
            },
        )

    provider_http(auth_api, handler)
    response = await auth_api.client.get(
        "/api/v1/auth/oauth/yandex/callback",
        params={
            "state": state,
            "code": "private-provider-code",
        },
    )
    assert_error(response, status, code)
    replay = await auth_api.client.get(
        "/api/v1/auth/oauth/yandex/callback",
        params={
            "state": state,
            "code": "private-provider-code",
        },
    )
    assert_error(replay, 400, "OAUTH_OPERATION_INVALID")
    assert len(requests) == 1
    await assert_unchanged(auth_api, purpose)


@pytest.mark.parametrize(
    "malformed", ["both", "neither", "duplicate", "empty-error", "missing-state"]
)
async def test_malformed_callback_does_not_consume_valid_operation(
    auth_api: AuthAPI, malformed: str
) -> None:
    state, _, _ = await start_operation(auth_api, "google", "login")
    params = [("state", state)]
    if malformed == "both":
        params += [("code", "private-code"), ("error", "access_denied")]
    elif malformed == "duplicate":
        params += [("code", "private-code"), ("code", "private-second-code")]
    elif malformed == "empty-error":
        params += [("error", "")]
    elif malformed == "missing-state":
        params = [("code", "private-code")]
    response = await auth_api.client.get("/api/v1/auth/oauth/google/callback", params=params)
    validation = malformed in {"empty-error", "missing-state"}
    assert_error(
        response,
        422 if validation else 400,
        "VALIDATION_ERROR" if validation else "OAUTH_OPERATION_INVALID",
    )
    assert await auth_api.redis.exists(OAuthStateStore.key("google", "state", state))
    cancelled = await auth_api.client.get(
        "/api/v1/auth/oauth/google/callback",
        params={
            "state": state,
            "error": "access_denied",
        },
    )
    assert_error(cancelled, 400, "OAUTH_ACCESS_DENIED")
    await assert_unchanged(auth_api, "login")


@pytest.mark.parametrize("corruption", ["payload", "envelope"])
async def test_corrupted_state_fails_closed(auth_api: AuthAPI, corruption: str) -> None:
    state, _, _ = await start_operation(auth_api, "google", "login")
    binding = auth_api.client.cookies.get("oauth_google")
    key = OAuthStateStore.key("google", "state", state)
    corrupted = (
        "private-malformed-data"
        if corruption == "envelope"
        else json.dumps(
            {
                "binding": hash_token(binding),
                "payload": "private-malformed-data",
            }
        )
    )
    await auth_api.redis.set(key, corrupted, ex=60)
    response = await auth_api.client.get(
        "/api/v1/auth/oauth/google/callback",
        params={
            "state": state,
            "code": "private-provider-code",
        },
    )
    assert_error(
        response,
        503 if corruption == "envelope" else 400,
        "SERVICE_UNAVAILABLE" if corruption == "envelope" else "OAUTH_OPERATION_INVALID",
    )
    await assert_unchanged(auth_api, "login")


@pytest.mark.parametrize("purpose", ["login", "link"])
async def test_corrupted_completion_does_not_mutate_account(
    auth_api: AuthAPI, purpose: str
) -> None:
    _, headers, device = await start_operation(auth_api, "google", purpose)
    store = OAuthStateStore(auth_api.redis)
    binding = auth_api.client.cookies.get("oauth_google")
    link = OAuthLinkContext(user_id=device.user_id, session_id=device.id) if device else None
    code = await store.complete_code("google", binding, OAuthIdentity(subject="subject"), link=link)
    kind = "link-complete" if link else "complete"
    key = OAuthStateStore.key("google", kind, code)
    await auth_api.redis.set(
        key,
        json.dumps(
            {
                "binding": hash_token(binding),
                "payload": "private-malformed-data",
            }
        ),
        ex=60,
    )
    response = await auth_api.client.post(
        f"/api/v1/auth/oauth/google/{'link/' if link else ''}complete",
        json={"code": code},
        headers=headers,
    )
    assert_error(response, 400, "OAUTH_OPERATION_INVALID")
    await assert_unchanged(auth_api, purpose)


async def test_redis_failure_after_successful_exchange_does_not_issue_ticket(
    auth_api: AuthAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, _, _ = await start_operation(auth_api, "yandex", "login")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=(
                {"access_token": "private-access-token"}
                if request.url.path == "/token"
                else {"id": "subject", "default_email": auth_api.email}
            ),
        )

    provider_http(auth_api, handler)
    monkeypatch.setattr(
        auth_api.redis, "set", AsyncMock(side_effect=RedisConnectionError("private"))
    )
    response = await auth_api.client.get(
        "/api/v1/auth/oauth/yandex/callback",
        params={
            "state": state,
            "code": "private-provider-code",
        },
    )
    assert_error(response, 503, "SERVICE_UNAVAILABLE")
    await assert_unchanged(auth_api, "login")
