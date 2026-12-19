import asyncio
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import func, select, update

from app.core.security import decode_access_token, hash_token
from app.modules.auth.models import EmailToken, ExternalIdentity
from app.modules.auth.oauth_provider import OAuthIdentity
from app.modules.auth.oauth_state import OAuthStateStore
from app.modules.users.models import User, UserProfile
from tests.integration.test_auth import AuthAPI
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

pytestmark = pytest.mark.docker


async def first_login(
    api: AuthAPI,
    key: rsa.RSAPrivateKey,
    provider: str = "google",
    *,
    subject: str | None = None,
    provider_data: dict[str, object] | None = None,
):
    configure_provider(api, provider)
    subject = subject or uuid4().hex
    state, nonce, _ = await begin(api, provider)
    mock_provider(api, subject, nonce, key, provider_data)
    code = completion_code(await callback(api, provider, state))
    response = await api.client.post(f"/api/v1/auth/oauth/{provider}/complete", json={"code": code})
    return response, subject


async def test_first_google_login_creates_passwordless_user_without_profile(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    response, subject = await first_login(auth_api, signing_key)
    assert response.status_code == 200, response.text
    user_id = decode_access_token(response.json()["access_token"], auth_api.settings).sub
    async with auth_api.app.state.sessionmaker() as session:
        user = await session.get(User, user_id)
        assert user.email == auth_api.email
        assert user.password_hash is None
        assert user.is_email_verified
        assert user.oauth_verification_binding_hash is None
        identity = await session.scalar(select(ExternalIdentity))
        assert identity.user_id == user_id and identity.subject == subject
        assert await session.scalar(select(func.count()).select_from(UserProfile)) == 0
    assert auth_api.publisher.messages == []
    profile = await auth_api.client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {response.json()['access_token']}"}
    )
    assert profile.status_code == 200
    assert profile.json()["profile"] is None
    assert profile.json()["onboarding"] == {"completed_at": None, "next_step": "birth_date"}
    again, _ = await first_login(auth_api, signing_key, subject=subject)
    assert again.status_code == 200
    assert decode_access_token(again.json()["access_token"], auth_api.settings).sub == user_id
    async with auth_api.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(User)) == 1
        assert await connection.scalar(select(func.count()).select_from(ExternalIdentity)) == 1


@pytest.mark.parametrize("provider", ["google", "yandex"])
async def test_provider_login_without_mailbox_confirmation(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey, provider: str
) -> None:
    auth_api.publisher.fail = True
    response, subject = await first_login(
        auth_api, signing_key, provider, provider_data={"email_verified": False}
    )
    assert response.status_code == 200, response.text
    assert "refresh_token" in auth_api.client.cookies
    assert "oauth_registration" not in auth_api.client.cookies
    token = response.json()["access_token"]
    user_id = decode_access_token(token, auth_api.settings).sub
    profile = await auth_api.client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert profile.status_code == 200
    assert (await auth_api.client.post("/api/v1/auth/refresh")).status_code == 200
    assert (await auth_api.resend()).status_code == 202
    forgot = await auth_api.client.post(
        "/api/v1/auth/password/forgot", json={"email": auth_api.email}
    )
    assert forgot.status_code == 202
    assert not auth_api.publisher.attempts
    async with auth_api.app.state.sessionmaker() as session:
        user = await session.get(User, user_id)
        assert not user.is_email_verified and user.password_hash is None
        assert user.oauth_verification_binding_hash is None
        assert await session.scalar(select(func.count()).select_from(EmailToken)) == 0
    again, _ = await first_login(auth_api, signing_key, provider, subject=subject)
    assert again.status_code == 200
    assert decode_access_token(again.json()["access_token"], auth_api.settings).sub == user_id


@pytest.mark.parametrize("provider", ["google", "yandex"])
async def test_provider_without_email_can_add_and_confirm_email(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey, provider: str
) -> None:
    data = {"email": None, "default_email": None}
    response, subject = await first_login(auth_api, signing_key, provider, provider_data=data)
    assert response.status_code == 200, response.text
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    client = auth_api.client
    methods = "/api/v1/auth/methods"
    before = (await client.get(methods, headers=headers)).json()
    assert before["providers"] == [provider] and before["email"] is None
    assert (await client.delete(f"{methods}/{provider}", headers=headers)).status_code == 409
    repeat, _ = await first_login(
        auth_api, signing_key, provider, subject=subject, provider_data=data
    )
    assert decode_access_token(repeat.json()["access_token"], auth_api.settings).sub == (
        decode_access_token(response.json()["access_token"], auth_api.settings).sub
    )
    assert not auth_api.publisher.messages
    requested = await client.post(
        "/api/v1/auth/email/link", headers=headers, json={"email": auth_api.email}
    )
    assert requested.status_code == 202
    token = auth_api.publisher.messages[-1][1]
    assert (await client.get(methods, headers=headers)).json()["email"] is None
    assert (await auth_api.verify(token)).status_code == 400
    other, _ = await first_login(auth_api, signing_key, provider, provider_data=data)
    other_headers = {"Authorization": f"Bearer {other.json()['access_token']}"}
    path = "/api/v1/auth/email/confirm"
    assert (
        await client.post(path, headers=other_headers, json={"token": token})
    ).status_code == 400
    assert (await client.post(path, headers=headers, json={"token": token})).status_code == 204
    assert (await client.post(path, headers=headers, json={"token": token})).status_code == 400
    after = (await client.get(methods, headers=headers)).json()
    assert after["email"] == auth_api.email and after["email_verified"]
    assert (await client.delete(f"{methods}/{provider}", headers=headers)).status_code == 409
    taken = await client.post(
        "/api/v1/auth/email/link", headers=other_headers, json={"email": auth_api.email}
    )
    assert taken.status_code == 409
    await client.post("/api/v1/auth/password/forgot", json={"email": auth_api.email})
    reset = await client.post(
        "/api/v1/auth/password/reset",
        json={
            "token": auth_api.publisher.messages[-1][1],
            "new_password": "Password123",
        },
    )
    assert reset.status_code == 204
    login = await client.post(
        "/api/v1/auth/login", data={"username": auth_api.email, "password": "Password123"}
    )
    password_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert (
        await client.delete(f"{methods}/{provider}", headers=password_headers)
    ).status_code == 204
    assert (await client.get(methods, headers=password_headers)).json()["providers"] == []


async def test_passwordless_login_change_and_initial_password_reset(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    response, _ = await first_login(auth_api, signing_key)
    access = response.json()["access_token"]
    login = await auth_api.client.post(
        "/api/v1/auth/login", data={"username": auth_api.email, "password": "Anything123"}
    )
    assert login.status_code == 401
    change = await auth_api.client.post(
        "/api/v1/auth/password/change",
        headers={"Authorization": f"Bearer {access}"},
        json={"old_password": "Anything123", "new_password": "Changed456"},
    )
    assert change.status_code == 400
    assert change.json()["error"]["code"] == "INVALID_CURRENT_PASSWORD"
    forgot = await auth_api.client.post(
        "/api/v1/auth/password/forgot", json={"email": auth_api.email}
    )
    assert forgot.status_code == 202
    token = auth_api.publisher.messages[-1][1]
    reset = await auth_api.client.post(
        "/api/v1/auth/password/reset", json={"token": token, "new_password": "Changed456"}
    )
    assert reset.status_code == 204
    sessions = await auth_api.client.get(
        "/api/v1/auth/sessions", headers={"Authorization": f"Bearer {access}"}
    )
    assert sessions.status_code == 401
    login = await auth_api.client.post(
        "/api/v1/auth/login", data={"username": auth_api.email, "password": "Changed456"}
    )
    assert login.status_code == 200


@pytest.mark.parametrize("same_subject", [True, False])
async def test_parallel_first_logins_do_not_duplicate_accounts(
    auth_api: AuthAPI, same_subject: bool
) -> None:
    store = OAuthStateStore(auth_api.redis)
    binding = uuid4().hex
    auth_api.client.cookies.set("oauth_google", binding)
    subject = uuid4().hex
    codes = [
        await store.complete_code(
            "google",
            binding,
            OAuthIdentity(
                subject=subject if same_subject or index == 0 else uuid4().hex,
                email=auth_api.email,
                email_verified=True,
            ),
        )
        for index in range(2)
    ]
    replies = await asyncio.gather(
        *[
            auth_api.client.post("/api/v1/auth/oauth/google/complete", json={"code": code})
            for code in codes
        ]
    )
    assert sorted(reply.status_code for reply in replies) == (
        [200, 200] if same_subject else [200, 409]
    )
    async with auth_api.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(User)) == 1
        assert await connection.scalar(select(func.count()).select_from(ExternalIdentity)) == 1


async def test_legacy_pending_oauth_registration_can_sign_in_without_old_link(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    response, subject = await first_login(auth_api, signing_key, "yandex")
    user_id = decode_access_token(response.json()["access_token"], auth_api.settings).sub
    async with auth_api.engine.begin() as connection:
        await connection.execute(
            update(User)
            .where(User.id == user_id)
            .values(oauth_verification_binding_hash=hash_token("old"))
        )
    auth_api.client.cookies.clear()
    repeated, _ = await first_login(auth_api, signing_key, "yandex", subject=subject)
    assert repeated.status_code == 200
    assert not auth_api.publisher.attempts
    async with auth_api.app.state.sessionmaker() as session:
        user = await session.get(User, user_id)
        assert user.oauth_verification_binding_hash is None and not user.is_email_verified
