import asyncio
import json
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr
from sqlalchemy import func, select, update

from app.core.security import decode_access_token, hash_token
from app.modules.auth.models import AuthSession, ExternalIdentity, RefreshToken
from app.modules.auth.oauth_router import get_oauth_http_client
from app.modules.auth.oauth_state import OAuthStateStore
from app.modules.users.models import User
from tests.auth.test_oauth_provider import google_token, jwks
from tests.integration.test_auth import AuthAPI
from tests.integration.test_auth import alembic_config as alembic_config
from tests.integration.test_auth import auth_api as auth_api
from tests.integration.test_auth import engine as engine
from tests.integration.test_auth import migrated_url as migrated_url

pytestmark = pytest.mark.docker


@pytest.fixture(scope="session")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


async def setup_identity(api: AuthAPI, provider: str, *, linked: bool = True) -> tuple[str, str]:
    assert (await api.register()).status_code == 202
    verified = await api.verify(api.publisher.messages[-1][1])
    user_id = decode_access_token(verified.json()["access_token"], api.settings).sub
    subject = uuid4().hex
    if linked:
        async with api.app.state.sessionmaker() as session, session.begin():
            session.add(ExternalIdentity(user_id=user_id, provider=provider, subject=subject))
    api.client.cookies.clear()
    configure_provider(api, provider)
    return str(user_id), subject


def configure_provider(api: AuthAPI, provider: str) -> None:
    for name, value in (
        ("client_id", "client-id"),
        ("client_secret", SecretStr("secret")),
        ("redirect_uri", f"http://test/api/v1/auth/oauth/{provider}/callback"),
    ):
        setattr(api.settings, f"{provider}_oauth_{name}", value)


async def begin(api: AuthAPI, provider: str) -> tuple[str, str, str]:
    response = await api.client.post(f"/api/v1/auth/oauth/{provider}/start")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert "refresh_token" not in cookie
    url = response.json()["authorization_url"]
    params = parse_qs(urlsplit(url).query)
    assert "calendar" not in params["scope"][0]
    return params["state"][0], params.get("nonce", [""])[0], url


def mock_provider(
    api: AuthAPI,
    subject: str,
    nonce: str,
    signing_key: rsa.RSAPrivateKey,
    provider_data: dict[str, object] | None = None,
) -> list[httpx.Request]:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/token":
            return httpx.Response(
                200,
                json={
                    "id_token": google_token(
                        signing_key,
                        **{
                            "sub": subject,
                            "nonce": nonce,
                            "email": api.email,
                            "email_verified": True,
                            "hd": "auth-tests.example.com",
                            **(provider_data or {}),
                        },
                    ),
                    "access_token": "provider-access",
                },
            )
        if request.url.path == "/oauth2/v3/certs":
            return httpx.Response(200, json=jwks(signing_key))
        return httpx.Response(
            200, json={"id": subject, "default_email": api.email, **(provider_data or {})}
        )

    async def dependency():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            yield client

    api.app.dependency_overrides[get_oauth_http_client] = dependency
    return requests


async def callback(api: AuthAPI, provider: str, state: str) -> httpx.Response:
    return await api.client.get(
        f"/api/v1/auth/oauth/{provider}/callback", params={"state": state, "code": "provider-code"}
    )


def completion_code(response: httpx.Response) -> str:
    assert response.status_code == 303, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    location = urlsplit(response.headers["location"])
    assert location.path == "/login/oauth/callback"
    assert not location.query
    assert "provider-access" not in response.headers["location"]
    return parse_qs(location.fragment)["code"][0]


@pytest.mark.parametrize("provider", ["google", "yandex"])
async def test_login_creates_normal_session_and_supports_refresh_logout(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey, provider: str
) -> None:
    user_id, subject = await setup_identity(auth_api, provider)
    state, nonce, _ = await begin(auth_api, provider)
    requests = mock_provider(auth_api, subject, nonce, signing_key)
    response = await callback(auth_api, provider, state)
    code = completion_code(response)
    assert "set-cookie" not in response.headers
    finished = await auth_api.client.post(
        f"/api/v1/auth/oauth/{provider}/complete", json={"code": code}
    )
    assert finished.status_code == 200, finished.text
    claims = decode_access_token(finished.json()["access_token"], auth_api.settings)
    assert str(claims.sub) == user_id
    assert "SameSite=strict" in finished.headers.get_list("set-cookie")[0]
    assert "HttpOnly" in finished.headers.get_list("set-cookie")[0]
    async with auth_api.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(AuthSession)) == 2
        refresh_hash = await connection.scalar(
            select(RefreshToken.token_hash).where(RefreshToken.session_id == claims.sid)
        )
    assert refresh_hash == hash_token(auth_api.client.cookies.get("refresh_token"))
    assert len(requests) == 2
    replay = await auth_api.client.post(
        f"/api/v1/auth/oauth/{provider}/complete", json={"code": code}
    )
    assert replay.status_code == 400
    assert (await callback(auth_api, provider, state)).status_code == 400
    assert len(requests) == 2
    assert (await auth_api.client.post("/api/v1/auth/refresh")).status_code == 200
    assert (await auth_api.client.post("/api/v1/auth/logout")).status_code == 204
    denied = await auth_api.client.get(
        "/api/v1/auth/sessions",
        headers={"Authorization": f"Bearer {finished.json()['access_token']}"},
    )
    assert denied.status_code == 401


@pytest.mark.parametrize("provider", ["google", "yandex"])
async def test_matching_email_does_not_link_or_create_account(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey, provider: str
) -> None:
    await setup_identity(auth_api, provider, linked=False)
    state, nonce, _ = await begin(auth_api, provider)
    mock_provider(auth_api, "unlinked", nonce, signing_key)
    code = completion_code(await callback(auth_api, provider, state))
    response = await auth_api.client.post(
        f"/api/v1/auth/oauth/{provider}/complete", json={"code": code}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "EMAIL_ALREADY_EXISTS"
    async with auth_api.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(User)) == 1
        assert await connection.scalar(select(func.count()).select_from(ExternalIdentity)) == 0
        assert await connection.scalar(select(func.count()).select_from(AuthSession)) == 1


@pytest.mark.parametrize("bad", ["missing-cookie", "wrong-cookie", "wrong-state", "expired-state"])
async def test_state_is_browser_bound_before_contacting_provider(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey, bad: str
) -> None:
    _, subject = await setup_identity(auth_api, "google")
    state, nonce, _ = await begin(auth_api, "google")
    requests = mock_provider(auth_api, subject, nonce, signing_key)
    original = list(auth_api.client.cookies.jar)
    if bad == "expired-state":
        await auth_api.redis.delete(OAuthStateStore.key("google", "state", state))
    elif bad == "wrong-state":
        state = "forged"
    else:
        auth_api.client.cookies.clear()
        if bad == "wrong-cookie":
            auth_api.client.cookies.set("oauth_google", "attacker")
    denied = await callback(auth_api, "google", state)
    assert denied.status_code == 400
    assert requests == []
    if bad in {"missing-cookie", "wrong-cookie"}:
        auth_api.client.cookies.clear()
        for saved in original:
            auth_api.client.cookies.jar.set_cookie(saved)
        assert (await callback(auth_api, "google", state)).status_code == 303


@pytest.mark.parametrize("state_change", ["inactive", "deleted", "unverified", "unlink"])
async def test_completion_rechecks_account_state(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey, state_change: str
) -> None:
    _, subject = await setup_identity(auth_api, "google")
    state, nonce, _ = await begin(auth_api, "google")
    mock_provider(auth_api, subject, nonce, signing_key)
    code = completion_code(await callback(auth_api, "google", state))
    async with auth_api.engine.begin() as connection:
        if state_change == "unlink":
            await connection.execute(ExternalIdentity.__table__.delete())
        else:
            changes = (
                {"is_active": False}
                if state_change == "inactive"
                else (
                    {"deleted_at": datetime.now(UTC)}
                    if state_change == "deleted"
                    else {"is_email_verified": False}
                )
            )
            await connection.execute(update(User).values(**changes))
    response = await auth_api.client.post("/api/v1/auth/oauth/google/complete", json={"code": code})
    assert response.status_code in {401, 403, 409}
    assert "set-cookie" not in response.headers
    async with auth_api.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(AuthSession)) == 1


async def test_cancellation_consumes_state_without_issuing_session(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    _, subject = await setup_identity(auth_api, "yandex")
    state, nonce, _ = await begin(auth_api, "yandex")
    requests = mock_provider(auth_api, subject, nonce, signing_key)
    response = await auth_api.client.get(
        "/api/v1/auth/oauth/yandex/callback",
        params={"state": state, "error": "access_denied", "error_description": "sensitive"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "OAUTH_ACCESS_DENIED"
    assert "sensitive" not in response.text
    assert (await callback(auth_api, "yandex", state)).status_code == 400
    assert requests == []


async def test_expired_code_and_cookie_theft_cannot_complete(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    _, subject = await setup_identity(auth_api, "google")
    state, nonce, _ = await begin(auth_api, "google")
    mock_provider(auth_api, subject, nonce, signing_key)
    code = completion_code(await callback(auth_api, "google", state))
    cookies = list(auth_api.client.cookies.jar)
    auth_api.client.cookies.clear()
    denied = await auth_api.client.post("/api/v1/auth/oauth/google/complete", json={"code": code})
    assert denied.status_code == 400
    for saved in cookies:
        auth_api.client.cookies.jar.set_cookie(saved)
    await auth_api.redis.delete(OAuthStateStore.key("google", "complete", code))
    expired = await auth_api.client.post("/api/v1/auth/oauth/google/complete", json={"code": code})
    assert expired.status_code == 400


async def test_parallel_completion_issues_at_most_one_session(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    _, subject = await setup_identity(auth_api, "google")
    state, nonce, _ = await begin(auth_api, "google")
    mock_provider(auth_api, subject, nonce, signing_key)
    code = completion_code(await callback(auth_api, "google", state))
    replies = await asyncio.gather(
        *[
            auth_api.client.post("/api/v1/auth/oauth/google/complete", json={"code": code})
            for _ in range(2)
        ]
    )
    assert sorted(response.status_code for response in replies) == [200, 400]


async def test_start_requires_origin_and_supports_disabled_provider(auth_api: AuthAPI) -> None:
    forbidden = await auth_api.client.post(
        "/api/v1/auth/oauth/google/start", headers={"Origin": "https://attacker.example"}
    )
    assert forbidden.status_code == 403
    disabled = await auth_api.client.post("/api/v1/auth/oauth/google/start")
    assert disabled.status_code == 503
    assert disabled.json()["error"]["code"] == "OAUTH_NOT_CONFIGURED"
    assert "set-cookie" not in disabled.headers


async def test_state_and_ticket_have_ttl_and_do_not_store_raw_browser_binding(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    _, subject = await setup_identity(auth_api, "google")
    state, nonce, _ = await begin(auth_api, "google")
    key = OAuthStateStore.key("google", "state", state)
    assert 0 < await auth_api.redis.ttl(key) <= 600
    raw = await auth_api.redis.get(key)
    assert auth_api.client.cookies.get("oauth_google").encode() not in raw
    assert state.encode() not in raw
    assert "verifier" in json.loads(json.loads(raw)["payload"])
    mock_provider(auth_api, subject, nonce, signing_key)
    code = completion_code(await callback(auth_api, "google", state))
    assert await auth_api.redis.get(key) is None
    assert 0 < await auth_api.redis.ttl(OAuthStateStore.key("google", "complete", code)) <= 90


async def test_provider_and_duplicate_query_cannot_swap_operation(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    _, subject = await setup_identity(auth_api, "google")
    state, nonce, _ = await begin(auth_api, "google")
    requests = mock_provider(auth_api, subject, nonce, signing_key)
    for name in ("client_id", "client_secret", "redirect_uri"):
        setattr(
            auth_api.settings,
            f"yandex_oauth_{name}",
            getattr(auth_api.settings, f"google_oauth_{name}"),
        )
    confused = await callback(auth_api, "yandex", state)
    assert confused.status_code == 400
    duplicate = await auth_api.client.get(
        "/api/v1/auth/oauth/google/callback",
        params=[("state", state), ("state", "forged"), ("code", "provider-code")],
    )
    assert duplicate.status_code == 400
    assert duplicate.headers["cache-control"] == "no-store"
    assert requests == []
    code = completion_code(await callback(auth_api, "google", state))
    confused_code = await auth_api.client.post(
        "/api/v1/auth/oauth/yandex/complete", json={"code": code}
    )
    assert confused_code.status_code == 400
    csrf = await auth_api.client.post(
        "/api/v1/auth/oauth/google/complete",
        json={"code": code},
        headers={"Origin": "https://attacker.example"},
    )
    assert csrf.status_code == 403
    valid = await auth_api.client.post("/api/v1/auth/oauth/google/complete", json={"code": code})
    assert valid.status_code == 200


@pytest.mark.parametrize("failure", ["rate-limit", "redis-down"])
async def test_oauth_limits_and_infrastructure_fail_closed(auth_api: AuthAPI, failure: str) -> None:
    from unittest.mock import AsyncMock

    from redis.exceptions import ConnectionError as RedisConnectionError

    from app.core.rate_limit import rate_limit_key

    await setup_identity(auth_api, "google")
    if failure == "rate-limit":
        # ASGITransport uses this client IP by default.
        await auth_api.redis.set(rate_limit_key("oauth", "127.0.0.1"), 30, ex=60)
    else:
        auth_api.redis.eval = AsyncMock(side_effect=RedisConnectionError("private details"))
    response = await auth_api.client.post("/api/v1/auth/oauth/google/start")
    assert response.status_code == (429 if failure == "rate-limit" else 503)
    assert "set-cookie" not in response.headers
    assert "private details" not in response.text
    if failure == "rate-limit":
        assert int(response.headers["retry-after"]) > 0


@pytest.mark.parametrize("failure", [None, "state", "subject"])
async def test_vk_login(auth_api: AuthAPI, failure: str | None) -> None:
    auth_api.settings.vk_oauth_client_id = "12345"
    from pydantic import AnyHttpUrl

    auth_api.settings.vk_oauth_redirect_uri = AnyHttpUrl(
        "http://test/api/v1/auth/oauth/vk/callback"
    )
    subject = "123456789"
    state, _, url = await begin(auth_api, "vk")
    assert urlsplit(url).netloc == "id.vk.ru"
    query = parse_qs(urlsplit(url).query)
    assert query["scope"] == ["email"]
    assert query["code_challenge_method"] == ["s256"]

    def handler(request: httpx.Request) -> httpx.Response:
        import base64
        import hashlib

        fields = parse_qs(request.content.decode())
        assert fields["client_id"] == ["12345"]
        assert "client_secret" not in fields
        if request.url.path == "/oauth2/auth":
            assert fields["state"] == [state] and fields["device_id"] == ["device"]
            assert fields["code"] == ["vk-code"]
            digest = hashlib.sha256(fields["code_verifier"][0].encode()).digest()
            assert query["code_challenge"] == [
                base64.urlsafe_b64encode(digest).decode().rstrip("=")
            ]
            return httpx.Response(
                200,
                json={
                    "access_token": "vk-token",
                    "user_id": int(subject),
                    "state": "wrong" if failure == "state" else state,
                },
            )
        assert request.url.path == "/oauth2/user_info"
        assert fields["access_token"] == ["vk-token"]
        return httpx.Response(
            200,
            json={
                "user": {
                    "user_id": "999" if failure == "subject" else subject,
                }
            },
        )

    async def dependency():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            yield client

    auth_api.app.dependency_overrides[get_oauth_http_client] = dependency
    path = "/api/v1/auth/oauth/vk/callback"
    params = {"state": state, "code": "vk-code"}
    assert (await auth_api.client.get(path, params=params)).status_code == 400
    result = await auth_api.client.get(path, params={**params, "device_id": "device"})
    if failure:
        assert result.status_code == 400
        assert "location" not in result.headers
        return
    code = completion_code(result)
    login = await auth_api.client.post("/api/v1/auth/oauth/vk/complete", json={"code": code})
    assert login.status_code == 200, login.text
    user_id = decode_access_token(login.json()["access_token"], auth_api.settings).sub
    profile = await auth_api.client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {login.json()['access_token']}"}
    )
    assert profile.status_code == 200 and profile.json()["email"] is None
    async with auth_api.engine.connect() as connection:
        assert (
            await connection.scalar(
                select(ExternalIdentity.user_id).where(
                    ExternalIdentity.provider == "vk", ExternalIdentity.subject == subject
                )
            )
            == user_id
        )
    assert not auth_api.publisher.attempts
    assert (await auth_api.client.post("/api/v1/auth/refresh")).status_code == 200
