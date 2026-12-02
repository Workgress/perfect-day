import asyncio
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import func, select, update

from app.core.security import AuthContext, decode_access_token, get_auth_context
from app.modules.auth.models import AuthSession, ExternalIdentity
from app.modules.auth.oauth_provider import OAuthIdentity
from app.modules.auth.oauth_state import OAuthLinkContext, OAuthStateStore
from app.modules.users.models import User, UserProfile
from tests.integration.test_auth import alembic_config as alembic_config
from tests.integration.test_auth import auth_api as auth_api
from tests.integration.test_auth import engine as engine
from tests.integration.test_auth import migrated_url as migrated_url
from tests.integration.test_oauth import (
    begin,
    callback,
    completion_code,
    configure_provider,
    mock_provider,
)
from tests.integration.test_oauth import signing_key as signing_key
from tests.integration.test_sessions import Device, SessionsAPI, bearer, device_from
from tests.integration.test_sessions import sessions_api as sessions_api

pytestmark = pytest.mark.docker


async def start_link(api: SessionsAPI, provider: str = "google", device: Device | None = None):
    configure_provider(api.api, provider)
    response = await api.api.client.post(
        f"/api/v1/auth/oauth/{provider}/link/start", headers=bearer(device or api.initial)
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    params = parse_qs(urlsplit(response.json()["authorization_url"]).query)
    return params["state"][0], params.get("nonce", [""])[0]


async def link_code(
    api: SessionsAPI,
    key: rsa.RSAPrivateKey,
    provider: str = "google",
    *,
    subject: str | None = None,
):
    state, nonce = await start_link(api, provider)
    subject = subject or uuid4().hex
    mock_provider(api.api, subject, nonce, key, {"email": None, "default_email": None})
    response = await callback(api.api, provider, state)
    code = completion_code(response)
    assert parse_qs(urlsplit(response.headers["location"]).fragment)["purpose"] == ["link"]
    return code, subject


async def finish(
    api: SessionsAPI, code: str, provider: str = "google", device: Device | None = None
):
    return await api.api.client.post(
        f"/api/v1/auth/oauth/{provider}/link/complete",
        json={"code": code},
        headers=bearer(device or api.initial),
    )


@pytest.mark.parametrize("provider", ["google", "yandex"])
async def test_linking_adds_login_to_current_account_without_changing_session(
    sessions_api: SessionsAPI, signing_key: rsa.RSAPrivateKey, provider: str
) -> None:
    api = sessions_api.api
    refresh_before = api.client.cookies.get("refresh_token")
    code, subject = await link_code(sessions_api, signing_key, provider)
    linked = await finish(sessions_api, code, provider)
    assert linked.status_code == 200, linked.text
    assert set(linked.json()) == {"message"}
    assert linked.headers["cache-control"] == "no-store"
    assert all("refresh_token=" not in value for value in linked.headers.get_list("set-cookie"))
    assert api.client.cookies.get("refresh_token") == refresh_before
    async with api.app.state.sessionmaker() as session:
        identity = await session.scalar(select(ExternalIdentity))
        assert identity.provider == provider and identity.subject == subject
        assert identity.user_id == sessions_api.initial.user_id
        assert await session.scalar(select(func.count()).select_from(User)) == 1
        assert await session.scalar(select(func.count()).select_from(AuthSession)) == 1
        assert await session.scalar(select(func.count()).select_from(UserProfile)) == 0
    assert (await finish(sessions_api, code, provider)).status_code == 400
    # Email is deliberately absent: the provider's stable ID alone signs in after linking.
    state, nonce, _ = await begin(api, provider)
    mock_provider(api, subject, nonce, signing_key, {"email": None, "default_email": None})
    login_code = completion_code(await callback(api, provider, state))
    logged_in = await api.client.post(
        f"/api/v1/auth/oauth/{provider}/complete", json={"code": login_code}
    )
    assert logged_in.status_code == 200
    assert (
        decode_access_token(logged_in.json()["access_token"], api.settings).sub
        == sessions_api.initial.user_id
    )


async def test_repeated_link_to_same_user_is_idempotent(
    sessions_api: SessionsAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    code, subject = await link_code(sessions_api, signing_key)
    assert (await finish(sessions_api, code)).status_code == 200
    again, _ = await link_code(sessions_api, signing_key, subject=subject)
    assert (await finish(sessions_api, again)).status_code == 200
    async with sessions_api.api.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(ExternalIdentity)) == 1


async def test_link_cannot_take_identity_from_another_user(
    sessions_api: SessionsAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    code, subject = await link_code(sessions_api, signing_key)
    other_id = uuid4()
    async with sessions_api.api.app.state.sessionmaker() as session, session.begin():
        session.add(
            User(
                id=other_id,
                email=f"{other_id}@auth-tests.example.com",
                password_hash="hash",
                is_email_verified=True,
            )
        )
        await session.flush()
        session.add(ExternalIdentity(user_id=other_id, provider="google", subject=subject))
    response = await finish(sessions_api, code)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "OAUTH_IDENTITY_ALREADY_LINKED"
    async with sessions_api.api.engine.connect() as connection:
        assert await connection.scalar(select(ExternalIdentity.user_id)) == other_id


@pytest.mark.parametrize("other", ["same-user-new-session", "other-user"])
async def test_link_is_bound_to_original_user_and_session(
    sessions_api: SessionsAPI, signing_key: rsa.RSAPrivateKey, other: str
) -> None:
    code, _ = await link_code(sessions_api, signing_key)
    if other == "same-user-new-session":
        device = await sessions_api.new_device()
    else:
        assert (
            await sessions_api.api.register(f"{uuid4()}@auth-tests.example.com")
        ).status_code == 202
        device = device_from(
            await sessions_api.api.verify(sessions_api.api.publisher.messages[-1][1]),
            sessions_api.api,
        )
    response = await finish(sessions_api, code, device=device)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "OAUTH_LINK_CONTEXT_MISMATCH"
    async with sessions_api.api.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(ExternalIdentity)) == 0


@pytest.mark.parametrize("state", ["revoked", "expired", "inactive", "deleted", "unverified"])
async def test_link_rechecks_authentication_inside_transaction(
    sessions_api: SessionsAPI, signing_key: rsa.RSAPrivateKey, state: str
) -> None:
    api = sessions_api.api
    code, _ = await link_code(sessions_api, signing_key)
    async with api.app.state.sessionmaker() as session:
        user = await session.get(User, sessions_api.initial.user_id)
    # Simulate authentication succeeding just before a concurrent revocation/account change.
    api.app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        user=user, session_id=sessions_api.initial.id
    )
    now = datetime.now(UTC)
    async with api.engine.begin() as connection:
        if state in {"revoked", "expired"}:
            changes = (
                {"revoked_at": now}
                if state == "revoked"
                else {
                    "created_at": now - timedelta(days=31),
                    "last_used_at": now - timedelta(days=31),
                    "expires_at": now - timedelta(seconds=1),
                }
            )
            await connection.execute(
                update(AuthSession)
                .where(AuthSession.id == sessions_api.initial.id)
                .values(**changes)
            )
        else:
            changes = (
                {"is_active": False}
                if state == "inactive"
                else ({"deleted_at": now} if state == "deleted" else {"is_email_verified": False})
            )
            await connection.execute(update(User).where(User.id == user.id).values(**changes))
    response = await finish(sessions_api, code)
    assert response.status_code == (403 if state == "unverified" else 401)
    async with api.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(ExternalIdentity)) == 0


async def test_refresh_in_original_session_can_finish_link(
    sessions_api: SessionsAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    code, _ = await link_code(sessions_api, signing_key)
    refreshed = device_from(
        await sessions_api.refresh(sessions_api.initial.refresh), sessions_api.api
    )
    assert refreshed.id == sessions_api.initial.id
    assert (await finish(sessions_api, code, device=refreshed)).status_code == 200


async def test_login_and_link_tickets_cannot_be_interchanged(
    sessions_api: SessionsAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    code, _ = await link_code(sessions_api, signing_key)
    confused = await sessions_api.api.client.post(
        "/api/v1/auth/oauth/google/complete", json={"code": code}
    )
    assert confused.status_code == 400
    assert (await finish(sessions_api, code)).status_code == 200
    state, nonce, _ = await begin(sessions_api.api, "google")
    mock_provider(sessions_api.api, "unlinked", nonce, signing_key)
    login_code = completion_code(await callback(sessions_api.api, "google", state))
    assert (await finish(sessions_api, login_code)).status_code == 400
    async with sessions_api.api.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(ExternalIdentity)) == 1


@pytest.mark.parametrize(
    "failure", ["cookie-missing", "cookie-wrong", "expired-code", "wrong-provider"]
)
async def test_invalid_operation_cannot_link(
    sessions_api: SessionsAPI, signing_key: rsa.RSAPrivateKey, failure: str
) -> None:
    api = sessions_api.api
    code, _ = await link_code(sessions_api, signing_key)
    provider = "google"
    if failure == "cookie-missing":
        api.client.cookies.clear()
    elif failure == "cookie-wrong":
        api.client.cookies.clear()
        api.client.cookies.set("oauth_google", "wrong-browser")
    elif failure == "expired-code":
        await api.redis.delete(OAuthStateStore.key("google", "link-complete", code))
    else:
        provider = "yandex"
    assert (await finish(sessions_api, code, provider)).status_code == 400
    async with api.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(ExternalIdentity)) == 0


async def test_cancellation_and_callback_replay_do_not_link(
    sessions_api: SessionsAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    state, nonce = await start_link(sessions_api)
    requests = mock_provider(sessions_api.api, "subject", nonce, signing_key)
    cancelled = await sessions_api.api.client.get(
        "/api/v1/auth/oauth/google/callback", params={"state": state, "error": "access_denied"}
    )
    assert cancelled.status_code == 400
    assert (await callback(sessions_api.api, "google", state)).status_code == 400
    assert requests == []


async def test_link_requires_bearer_and_trusted_origin(sessions_api: SessionsAPI) -> None:
    for action in ("start", "complete"):
        path = f"/api/v1/auth/oauth/google/link/{action}"
        body = {"code": "unknown"} if action == "complete" else None
        no_auth = await sessions_api.api.client.post(path, json=body)
        assert no_auth.status_code == 401
        csrf = await sessions_api.api.client.post(
            path,
            json=body,
            headers={**bearer(sessions_api.initial), "Origin": "https://attacker.example"},
        )
        assert csrf.status_code == 403


async def test_parallel_claims_do_not_transfer_identity(sessions_api: SessionsAPI) -> None:
    api = sessions_api.api
    assert (await api.register(f"{uuid4()}@auth-tests.example.com")).status_code == 202
    other = device_from(await api.verify(api.publisher.messages[-1][1]), api)
    binding, subject = uuid4().hex, uuid4().hex
    api.client.cookies.set("oauth_google", binding)
    store = OAuthStateStore(api.redis)
    devices = [sessions_api.initial, other]
    codes = [
        await store.complete_code(
            "google",
            binding,
            OAuthIdentity(subject=subject),
            link=OAuthLinkContext(user_id=device.user_id, session_id=device.id),
        )
        for device in devices
    ]
    replies = await asyncio.gather(
        *[
            finish(sessions_api, code, device=device)
            for code, device in zip(codes, devices, strict=True)
        ]
    )
    assert sorted(response.status_code for response in replies) == [200, 409]
    winner = devices[
        next(index for index, response in enumerate(replies) if response.status_code == 200)
    ]
    async with api.engine.connect() as connection:
        assert await connection.scalar(select(ExternalIdentity.user_id)) == winner.user_id
        assert await connection.scalar(select(func.count()).select_from(ExternalIdentity)) == 1
