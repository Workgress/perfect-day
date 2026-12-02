"""Server-to-server exchanges; provider tokens never leave this module."""

import base64
import hashlib
import secrets
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
import jwt

from app.core.config import Settings
from app.core.errors import AppError

type OAuthProvider = Literal["google", "yandex"]


def oauth_error(code: str = "OAUTH_PROVIDER_ERROR") -> AppError:
    return AppError(400, code, "Не удалось завершить вход через провайдера")


@dataclass(frozen=True)
class OAuthClient:
    provider: OAuthProvider
    client_id: str
    client_secret: str = field(repr=False)
    redirect_uri: str

    @classmethod
    def configured(cls, provider: OAuthProvider, settings: Settings) -> "OAuthClient":
        client_id = getattr(settings, f"{provider}_oauth_client_id")
        secret = getattr(settings, f"{provider}_oauth_client_secret").get_secret_value()
        uri = getattr(settings, f"{provider}_oauth_redirect_uri")
        if not client_id or not secret or uri is None or settings.jwt_secret is None:
            raise AppError(503, "OAUTH_NOT_CONFIGURED", "Вход через провайдера не настроен")
        return cls(provider, client_id, secret, str(uri))

    def authorization_url(self, state: str, verifier: str, nonce: str) -> str:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "state": state,
            "code_challenge": challenge.rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }
        if self.provider == "google":
            endpoint = "https://accounts.google.com/o/oauth2/v2/auth"
            params.update(scope="openid email", nonce=nonce)
        else:
            endpoint = "https://oauth.yandex.ru/authorize"
            params["scope"] = "login:info login:email"
        return f"{endpoint}?{urlencode(params)}"

    async def identity(
        self, code: str, verifier: str, nonce: str, client: httpx.AsyncClient
    ) -> str:
        endpoint = (
            "https://oauth2.googleapis.com/token"
            if self.provider == "google"
            else "https://oauth.yandex.ru/token"
        )
        try:
            token = await self._json(
                client,
                "POST",
                endpoint,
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
                return await self._google_subject(token, nonce, client)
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
            return self._subject(info.get("id"))
        except httpx.HTTPError:
            raise AppError(
                503, "OAUTH_PROVIDER_UNAVAILABLE", "Провайдер временно недоступен"
            ) from None
        except (ValueError, KeyError, TypeError, jwt.PyJWTError):
            raise oauth_error() from None

    @staticmethod
    async def _json(
        client: httpx.AsyncClient, method: str, url: str, **kwargs: Any
    ) -> dict[str, Any]:
        response = await client.request(method, url, **kwargs)
        if response.status_code == 429 or response.status_code >= 500:
            raise AppError(503, "OAUTH_PROVIDER_UNAVAILABLE", "Провайдер временно недоступен")
        if response.status_code != 200:
            raise oauth_error()
        body = response.json()
        if not isinstance(body, dict) or "error" in body:
            raise oauth_error()
        return body

    async def _google_subject(
        self, token: dict[str, Any], nonce: str, client: httpx.AsyncClient
    ) -> str:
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
        return self._subject(claims["sub"])

    @staticmethod
    def _subject(value: object) -> str:
        if not isinstance(value, str) or not value.strip() or len(value) > 255:
            raise oauth_error()
        return value
