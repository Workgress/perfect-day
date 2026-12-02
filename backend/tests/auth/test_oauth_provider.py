import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr, ValidationError

from app.core.config import Env, Settings
from app.core.errors import AppError
from app.modules.auth.oauth_provider import OAuthClient


@pytest.fixture(scope="session")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def google_token(key: rsa.RSAPrivateKey, **changes: object) -> str:
    now = datetime.now(UTC)
    claims = {
        "iss": "https://accounts.google.com",
        "aud": "client-id",
        "sub": "google-subject",
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "nonce": "nonce",
        **changes,
    }
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test-key"})


def jwks(key: rsa.RSAPrivateKey) -> dict[str, object]:
    return {
        "keys": [
            {
                **json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())),
                "kid": "test-key",
                "alg": "RS256",
                "use": "sig",
            }
        ]
    }


@pytest.mark.parametrize("provider", ["google", "yandex"])
def test_authorization_requests_only_identity_and_uses_pkce(provider: str) -> None:
    client = OAuthClient(provider, "client-id", "secret", "https://api.example.com/callback")
    url = urlsplit(client.authorization_url("state", "verifier", "nonce"))
    query = parse_qs(url.query)
    assert query["state"] == ["state"]
    assert query["response_type"] == ["code"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"] != ["verifier"]
    assert "calendar" not in query["scope"][0]
    assert "secret" not in url.query
    assert "secret" not in repr(client)
    assert ("nonce" in query) == (provider == "google")


@pytest.mark.parametrize("provider", ["google", "yandex"])
def test_linking_requests_explicit_account_selection(provider: str) -> None:
    client = OAuthClient(provider, "client-id", "secret", "https://api.example.com/callback")
    query = parse_qs(
        urlsplit(client.authorization_url("state", "verifier", "nonce", linking=True)).query
    )
    if provider == "google":
        assert query["prompt"] == ["select_account consent"]
    else:
        assert query["force_confirm"] == ["yes"]
    assert "calendar" not in query["scope"][0]


async def test_google_checks_signed_identity(signing_key: rsa.RSAPrivateKey) -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/token":
            data = parse_qs(request.content.decode())
            assert data["code_verifier"] == ["verifier"]
            assert data["client_secret"] == ["secret"]
            return httpx.Response(200, json={"id_token": google_token(signing_key)})
        assert str(request.url) == "https://www.googleapis.com/oauth2/v3/certs"
        return httpx.Response(200, json=jwks(signing_key))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        subject = await OAuthClient("google", "client-id", "secret", "https://api/cb").identity(
            "code", "verifier", "nonce", http
        )
    assert subject.subject == "google-subject"
    assert len(seen) == 2


@pytest.mark.parametrize(
    ("email", "verified", "hosted", "expected"),
    [
        ("User@GMAIL.COM", True, None, True),
        ("user@gmail.com", False, None, False),
        ("user@gmail.com", "true", None, False),
        ("user@company.example", True, "company.example", True),
        ("user@company.example", True, None, False),
        ("user@company.example", True, "", False),
        ("invalid-address", True, "company.example", False),
        (None, True, "company.example", False),
    ],
)
async def test_google_email_trust_and_normalization(
    signing_key: rsa.RSAPrivateKey, email: object, verified: object, hosted: object, expected: bool
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        token = google_token(signing_key, email=email, email_verified=verified, hd=hosted)
        return httpx.Response(
            200, json={"id_token": token} if request.url.path == "/token" else jwks(signing_key)
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        identity = await OAuthClient("google", "client-id", "secret", "https://api/cb").identity(
            "code", "verifier", "nonce", http
        )
    assert identity.email_verified == expected
    if isinstance(email, str) and "@" in email:
        assert identity.email == email.lower()
    else:
        assert identity.email is None


@pytest.mark.parametrize(
    "changes",
    [
        {"iss": "https://attacker.example"},
        {"aud": "other-client"},
        {"exp": 1},
        {"iat": 4102444800},
        {"nonce": "other-browser"},
        {"nonce": None},
        {"sub": ""},
        {"sub": 123},
        {"aud": ["client-id", "other-client"]},
        {"azp": "other-client"},
    ],
)
async def test_google_rejects_invalid_claims(
    signing_key: rsa.RSAPrivateKey, changes: dict[str, object]
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = {"id_token": google_token(signing_key, **changes)}
        return httpx.Response(200, json=body if request.url.path == "/token" else jwks(signing_key))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(AppError) as error:
            await OAuthClient("google", "client-id", "secret", "https://api/cb").identity(
                "code", "verifier", "nonce", http
            )
    assert error.value.body.code == "OAUTH_PROVIDER_ERROR"


@pytest.mark.parametrize("token_kind", ["unsigned", "bad-signature", "unknown-key", "no-nonce"])
async def test_google_rejects_invalid_signatures_and_missing_claims(
    signing_key: rsa.RSAPrivateKey, token_kind: str
) -> None:
    token = google_token(signing_key)
    if token_kind == "unsigned":
        token = jwt.encode({"sub": "forged"}, "x" * 32, algorithm="HS256")
    elif token_kind == "bad-signature":
        token = google_token(rsa.generate_private_key(public_exponent=65537, key_size=2048))
    elif token_kind == "no-nonce":
        claims = jwt.decode(token, options={"verify_signature": False})
        del claims["nonce"]
        token = jwt.encode(claims, signing_key, algorithm="RS256", headers={"kid": "test-key"})

    def handler(request: httpx.Request) -> httpx.Response:
        keys = {"keys": []} if token_kind == "unknown-key" else jwks(signing_key)
        return httpx.Response(
            200, json={"id_token": token} if request.url.path == "/token" else keys
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(AppError):
            await OAuthClient("google", "client-id", "secret", "https://api/cb").identity(
                "code", "verifier", "nonce", http
            )


async def test_yandex_fetches_identity_with_token_in_header() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            return httpx.Response(200, json={"access_token": "private-token"})
        assert request.headers["authorization"] == "OAuth private-token"
        assert str(request.url) == "https://login.yandex.ru/info?format=json"
        return httpx.Response(200, json={"id": "stable-id", "default_email": "changed@example.com"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        subject = await OAuthClient("yandex", "client-id", "secret", "https://api/cb").identity(
            "code", "verifier", "nonce", http
        )
    assert subject.subject == "stable-id"
    assert subject.email == "changed@example.com"
    assert not subject.email_verified


@pytest.mark.parametrize("status", [302, 400, 401, 429, 500])
async def test_provider_errors_are_sanitized(status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": "private provider details"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(AppError) as error:
            await OAuthClient("yandex", "client-id", "secret", "https://api/cb").identity(
                "code", "verifier", "nonce", http
            )
    assert error.value.status_code == (503 if status >= 429 else 400)
    assert "private" not in str(error.value)


@pytest.mark.parametrize("provider", ["google", "yandex"])
@pytest.mark.parametrize(
    ("status", "provider_error", "expected_status", "expected_code"),
    [
        (400, "invalid_grant", 400, "OAUTH_CODE_INVALID"),
        (400, "bad_verification_code", 400, "OAUTH_CODE_INVALID"),
        (401, "invalid_client", 503, "OAUTH_CONFIGURATION_ERROR"),
        (400, "unauthorized_client", 503, "OAUTH_CONFIGURATION_ERROR"),
        (400, "invalid_scope", 503, "OAUTH_CONFIGURATION_ERROR"),
        (400, "redirect_uri_mismatch", 503, "OAUTH_CONFIGURATION_ERROR"),
        (400, "access_denied", 400, "OAUTH_ACCESS_DENIED"),
        (200, "temporarily_unavailable", 503, "OAUTH_PROVIDER_UNAVAILABLE"),
        (200, "server_error", 503, "OAUTH_PROVIDER_UNAVAILABLE"),
        (500, "invalid_grant", 503, "OAUTH_PROVIDER_UNAVAILABLE"),
        (429, "invalid_grant", 503, "OAUTH_PROVIDER_UNAVAILABLE"),
        (400, "private-error-code", 400, "OAUTH_PROVIDER_ERROR"),
        (400, ["invalid_grant"], 400, "OAUTH_PROVIDER_ERROR"),
    ],
)
async def test_token_errors_distinguish_retry_and_configuration(
    provider: str, status: int, provider_error: object, expected_status: int, expected_code: str
) -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            status,
            json={
                "error": provider_error,
                "error_description": "private-token-and-client-secret",
                "error_uri": "https://attacker.example",
                "access_token": "private-token",
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(AppError) as error:
            await OAuthClient(provider, "client-id", "secret", "https://api/cb").identity(
                "code", "verifier", "nonce", http
            )
    assert error.value.status_code == expected_status
    assert error.value.body.code == expected_code
    assert error.value.body.details == {}
    assert "private" not in str(error.value) and "attacker" not in str(error.value)
    assert len(requests) == 1


async def test_userinfo_error_is_not_treated_as_token_exchange_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=(
                {"access_token": "private-token"}
                if request.url.path == "/token"
                else {"error": "invalid_client", "error_description": "private"}
            ),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(AppError) as error:
            await OAuthClient("yandex", "client-id", "secret", "https://api/cb").identity(
                "code", "verifier", "nonce", http
            )
    assert error.value.body.code == "OAUTH_PROVIDER_ERROR"


@pytest.mark.parametrize("content", [b"<html>private error</html>", b"null", b"\xff\xfe"])
async def test_non_json_error_responses_are_safe(content: bytes) -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(400, content=content))
    ) as http:
        with pytest.raises(AppError) as error:
            await OAuthClient("google", "client-id", "secret", "https://api/cb").identity(
                "code", "verifier", "nonce", http
            )
    assert error.value.body.code == "OAUTH_PROVIDER_ERROR"


@pytest.mark.parametrize("claim", ["exp", "iat"])
async def test_google_rejects_nonfinite_timestamps_without_server_error(
    signing_key: rsa.RSAPrivateKey, claim: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = {"id_token": google_token(signing_key, **{claim: float("inf")})}
        return httpx.Response(200, json=body if request.url.path == "/token" else jwks(signing_key))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(AppError) as error:
            await OAuthClient("google", "client-id", "secret", "https://api/cb").identity(
                "code", "verifier", "nonce", http
            )
    assert error.value.body.code == "OAUTH_PROVIDER_ERROR"


async def test_network_errors_are_sanitized() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("sensitive", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(AppError) as error:
            await OAuthClient("google", "client-id", "secret", "https://api/cb").identity(
                "code", "verifier", "nonce", http
            )
    assert error.value.status_code == 503
    assert "sensitive" not in str(error.value)


@pytest.mark.parametrize("body", [[], {}, {"access_token": ""}, {"access_token": "bad\r\ntoken"}])
async def test_malformed_provider_data_is_rejected(body: object) -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    ) as http:
        with pytest.raises(AppError):
            await OAuthClient("yandex", "client-id", "secret", "https://api/cb").identity(
                "code", "verifier", "nonce", http
            )


@pytest.mark.parametrize("provider", ["google", "yandex"])
def test_provider_is_disabled_until_fully_configured(provider: str) -> None:
    settings = Settings(_env_file=None, env=Env.TEST, jwt_secret=SecretStr("x" * 32))
    with pytest.raises(AppError) as error:
        OAuthClient.configured(provider, settings)
    assert error.value.body.code == "OAUTH_NOT_CONFIGURED"
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{f"{provider}_oauth_client_id": "only-client"})


@pytest.mark.parametrize(
    "uri",
    [
        "http://api.example/cb",
        "https://api.example/cb?x=1",
        "https://api.example/cb#fragment",
        "https://user:pass@api.example/cb",
    ],
)
def test_deployed_redirect_is_secure_and_fixed(uri: str) -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            env=Env.PRODUCTION,
            jwt_secret=SecretStr("x" * 32),
            frontend_url="https://app.example",
            google_oauth_client_id="client-id",
            google_oauth_client_secret=SecretStr("secret"),
            google_oauth_redirect_uri=uri,
        )
