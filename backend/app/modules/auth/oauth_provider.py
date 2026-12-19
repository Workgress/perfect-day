"""Server-to-server exchanges; provider tokens never leave this module."""

import base64
import hashlib
import secrets
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
import jwt
from pydantic import BaseModel, ConfigDict, EmailStr, Field, TypeAdapter, ValidationError

from app.core.config import Settings
from app.core.errors import AppError
from app.modules.auth.oauth_errors import oauth_error, provider_response_error, provider_unavailable

type OAuthProvider = Literal["google", "yandex", "vk"]
GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"


class OAuthIdentity(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    subject: str = Field(min_length=1, max_length=255)
    email: str | None = Field(default=None, repr=False)
    email_verified: bool = False


def provider_email(value: object) -> str | None:
    try:
        return str(TypeAdapter(EmailStr).validate_python(value)).lower()
    except ValidationError:
        return None


@dataclass(frozen=True)
class OAuthClient:
    provider: OAuthProvider
    client_id: str
    client_secret: str = field(repr=False)
    redirect_uri: str

    @classmethod
    def configured(cls, provider: OAuthProvider, settings: Settings) -> "OAuthClient":
        client_id = getattr(settings, f"{provider}_oauth_client_id")
        secret = (
            ""
            if provider == "vk"
            else getattr(settings, f"{provider}_oauth_client_secret").get_secret_value()
        )
        uri = getattr(settings, f"{provider}_oauth_redirect_uri")
        if (
            not client_id
            or (provider != "vk" and not secret)
            or uri is None
            or settings.jwt_secret is None
        ):
            raise AppError(503, "OAUTH_NOT_CONFIGURED", "Вход через провайдера не настроен")
        return cls(provider, client_id, secret, str(uri))

    def authorization_code_parameters(self, state: str, verifier: str) -> dict[str, str]:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        return {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "state": state,
            "code_challenge": challenge.rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }

    def authorization_url(
        self, state: str, verifier: str, nonce: str, *, linking: bool = False
    ) -> str:
        params = self.authorization_code_parameters(state, verifier)
        if self.provider == "google":
            endpoint = GOOGLE_AUTHORIZE_URL
            params.update(scope="openid email", nonce=nonce)
            if linking:
                params["prompt"] = "select_account consent"
        elif self.provider == "vk":
            endpoint = "https://id.vk.ru/authorize"
            params.update(scope="email", code_challenge_method="s256")
        else:
            endpoint = "https://oauth.yandex.ru/authorize"
            params["scope"] = "login:info login:email"
            if linking:
                params["force_confirm"] = "yes"
        return f"{endpoint}?{urlencode(params)}"

    async def identity(
        self,
        code: str,
        verifier: str,
        nonce: str,
        client: httpx.AsyncClient,
        *,
        state: str = "",
        device_id: str | None = None,
    ) -> OAuthIdentity:
        endpoint = (
            GOOGLE_TOKEN_URL if self.provider == "google" else "https://oauth.yandex.ru/token"
        )
        try:
            if self.provider == "vk":
                if not state or not device_id:
                    raise oauth_error()
                return await self._vk_identity(client, code, verifier, state, device_id)
            token = await self._json(
                client,
                "POST",
                endpoint,
                token_exchange=True,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "redirect_uri": self.redirect_uri,
                    "code_verifier": verifier,
                },
            )
            if self.provider == "google":
                return await self.google_identity(token, nonce, client)
            access = token.get("access_token")
            if not isinstance(access, str) or not access or "\r" in access or "\n" in access:
                raise oauth_error()
            info = await self._json(
                client,
                "GET",
                "https://login.yandex.ru/info",
                params={"format": "json"},
                headers={"Authorization": f"OAuth {access}"},
            )
            return OAuthIdentity(
                subject=self._subject(info.get("id")),
                email=provider_email(info.get("default_email")),
            )
        except httpx.HTTPError:
            raise provider_unavailable() from None
        except (ValueError, KeyError, TypeError, OverflowError, jwt.PyJWTError):
            raise oauth_error() from None

    @staticmethod
    async def _json(
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        token_exchange: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        response = await client.request(method, url, **kwargs)
        if response.status_code == 429 or response.status_code >= 500:
            raise provider_unavailable()
        # Error codes are interpreted only on token responses, never on userinfo/JWKS.
        # Redirects are rejected before reading their body and are never followed.
        if response.status_code != 200 and not (
            token_exchange and response.status_code in {400, 401, 403}
        ):
            raise oauth_error()
        body = response.json()
        if not isinstance(body, dict):
            raise oauth_error()
        if "error" in body:
            if token_exchange:
                raise provider_response_error(body["error"], token_exchange=True)
            raise oauth_error()
        if response.status_code != 200:
            raise oauth_error()
        return body

    async def _vk_identity(
        self, client: httpx.AsyncClient, code: str, verifier: str, state: str, device_id: str
    ) -> OAuthIdentity:
        token = await self._json(
            client,
            "POST",
            "https://id.vk.ru/oauth2/auth",
            token_exchange=True,
            data={
                "grant_type": "authorization_code",
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "code_verifier": verifier,
                "code": code,
                "state": state,
                "device_id": device_id,
            },
        )
        access = token.get("access_token")
        if not isinstance(access, str) or not access or token.get("state") != state:
            raise oauth_error()
        info = await self._json(
            client,
            "POST",
            "https://id.vk.ru/oauth2/user_info",
            data={"client_id": self.client_id, "access_token": access},
        )
        user = info.get("user")
        if not isinstance(user, dict):
            raise oauth_error()
        subject = str(user.get("user_id"))
        if not subject.isascii() or not subject.isdecimal() or subject != str(token.get("user_id")):
            raise oauth_error()
        return OAuthIdentity(
            subject=self._subject(subject), email=provider_email(user.get("email"))
        )

    async def google_identity(
        self, token: dict[str, Any], nonce: str, client: httpx.AsyncClient
    ) -> OAuthIdentity:
        encoded = token.get("id_token")
        if not isinstance(encoded, str):
            raise oauth_error()
        header = jwt.get_unverified_header(encoded)
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise oauth_error()
        jwks = await self._json(client, "GET", "https://www.googleapis.com/oauth2/v3/certs")
        keys = jwks.get("keys")
        if not isinstance(keys, list):
            raise oauth_error()
        matching = [
            key for key in keys if isinstance(key, dict) and key.get("kid") == header["kid"]
        ]
        if len(matching) != 1:
            raise oauth_error()
        key = jwt.PyJWK.from_dict(matching[0], algorithm="RS256")
        claims = jwt.decode(
            encoded,
            key.key,
            algorithms=["RS256"],
            audience=self.client_id,
            issuer=["https://accounts.google.com", "accounts.google.com"],
            options={"require": ["iss", "aud", "sub", "iat", "exp", "nonce"]},
        )
        returned_nonce = claims.get("nonce")
        if not isinstance(returned_nonce, str) or not secrets.compare_digest(returned_nonce, nonce):
            raise oauth_error()
        audience = claims["aud"]
        if ((isinstance(audience, list) and len(audience) > 1) or "azp" in claims) and claims.get(
            "azp"
        ) != self.client_id:
            raise oauth_error()
        email = provider_email(claims.get("email"))
        hosted = isinstance(claims.get("hd"), str) and bool(claims["hd"])
        verified = (
            email is not None
            and claims.get("email_verified") is True
            and (email.endswith("@gmail.com") or hosted)
        )
        return OAuthIdentity(
            subject=self._subject(claims["sub"]), email=email, email_verified=verified
        )

    @staticmethod
    def _subject(value: object) -> str:
        if not isinstance(value, str) or not value.strip() or len(value) > 255:
            raise oauth_error()
        return value
