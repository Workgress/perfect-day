import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import func, select, update

from app.core.rate_limit import rate_limit_key
from app.core.security import decode_access_token, hash_token
from app.modules.auth.models import AuthSession, ExternalIdentity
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
async def test_untrusted_email_requires_confirmation_in_original_browser(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey, provider: str
) -> None:
    response, subject = await first_login(
        auth_api, signing_key, provider, provider_data={"email_verified": False}
    )
    assert response.status_code == 202, response.text
    assert set(response.json()) == {"message"}
    assert "refresh_token" not in auth_api.client.cookies
    binding = auth_api.client.cookies.get("oauth_registration")
    assert binding
    assert "HttpOnly" in response.headers.get_list("set-cookie")[0]
    async with auth_api.app.state.sessionmaker() as session:
        user = await session.scalar(select(User))
        assert not user.is_email_verified and user.password_hash is None
        assert user.oauth_verification_binding_hash == hash_token(binding)
        assert await session.scalar(select(func.count()).select_from(AuthSession)) == 0
    token = auth_api.publisher.messages[-1][1]
    cookies = list(auth_api.client.cookies.jar)
    auth_api.client.cookies.clear()
    denied = await auth_api.verify(token)
    assert denied.status_code == 400
    assert denied.json()["error"]["code"] == "OAUTH_VERIFICATION_BROWSER_REQUIRED"
    for saved in cookies:
        auth_api.client.cookies.jar.set_cookie(saved)
    verified = await auth_api.verify(token)
    assert verified.status_code == 200, verified.text
    assert "oauth_registration" not in auth_api.client.cookies
    async with auth_api.app.state.sessionmaker() as session:
        user = await session.scalar(select(User))
        assert user.is_email_verified and user.oauth_verification_binding_hash is None
    assert (await auth_api.verify(token)).status_code == 400
    again, _ = await first_login(auth_api, signing_key, provider, subject=subject)
    assert again.status_code == 200


@pytest.mark.parametrize("provider", ["google", "yandex"])
async def test_missing_email_does_not_create_partial_account(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey, provider: str
) -> None:
    response, _ = await first_login(
        auth_api, signing_key, provider, provider_data={"email": None, "default_email": None}
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "OAUTH_EMAIL_REQUIRED"
    async with auth_api.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(User)) == 0
        assert await connection.scalar(select(func.count()).select_from(ExternalIdentity)) == 0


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


async def test_email_resend_cannot_remove_oauth_browser_binding(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    pending, subject = await first_login(auth_api, signing_key, "yandex")
    assert pending.status_code == 202
    token = auth_api.publisher.messages[-1][1]
    await auth_api.redis.delete(rate_limit_key("verification-email", auth_api.email))
    resend = await auth_api.resend()
    assert resend.status_code == 202
    assert len(auth_api.publisher.messages) == 1
    assert (await auth_api.verify(token)).status_code == 200
    assert (await first_login(auth_api, signing_key, "yandex", subject=subject))[
        0
    ].status_code == 200


async def test_restarting_oauth_reissues_email_and_recovers_lost_browser_cookie(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey
) -> None:
    _, subject = await first_login(auth_api, signing_key, "yandex")
    old_token = auth_api.publisher.messages[-1][1]
    old_binding = auth_api.client.cookies.get("oauth_registration")
    auth_api.client.cookies.clear()
    await auth_api.redis.delete(rate_limit_key("verification-email", auth_api.email))
    repeated, _ = await first_login(auth_api, signing_key, "yandex", subject=subject)
    assert repeated.status_code == 202
    assert auth_api.client.cookies.get("oauth_registration") != old_binding
    assert (await auth_api.verify(old_token)).status_code == 400
    new_token = auth_api.publisher.messages[-1][1]
    assert (await auth_api.verify(new_token)).status_code == 200


@pytest.mark.parametrize("fail", ["mail", "expired"])
async def test_pending_registration_handles_mail_failure_and_expiration(
    auth_api: AuthAPI, signing_key: rsa.RSAPrivateKey, fail: str
) -> None:
    if fail == "mail":
        auth_api.publisher.fail = True
    response, subject = await first_login(auth_api, signing_key, "yandex")
    if fail == "mail":
        assert response.status_code == 503
        auth_api.publisher.fail = False
        retry, _ = await first_login(auth_api, signing_key, "yandex", subject=subject)
        assert retry.status_code == 202
    else:
        from app.modules.auth.models import EmailToken

        now = datetime.now(UTC)
        async with auth_api.engine.begin() as connection:
            await connection.execute(
                update(EmailToken).values(
                    created_at=now - timedelta(hours=25), expires_at=now - timedelta(hours=1)
                )
            )
        assert (await auth_api.verify(auth_api.publisher.messages[-1][1])).status_code == 400
    async with auth_api.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(AuthSession)) == 0
