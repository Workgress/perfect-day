"""Expiring, browser-bound OAuth operations. Consumption is atomic in Redis."""

import json
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.errors import AppError
from app.core.rate_limit import unavailable
from app.core.security import generate_token, hash_token
from app.modules.auth.oauth_provider import OAuthIdentity, OAuthProvider

STATE_TTL = 600
COMPLETION_TTL = 90

_CONSUME = """
local value = redis.call('GET', KEYS[1])
if not value then return nil end
local parsed = cjson.decode(value)
if parsed.binding ~= ARGV[1] then return nil end
redis.call('DEL', KEYS[1])
return value
"""


class OAuthLinkContext(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    user_id: UUID
    session_id: UUID


class OAuthLinkCompletion(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    identity: OAuthIdentity
    link: OAuthLinkContext


class OAuthState(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    verifier: str = Field(repr=False)
    nonce: str = Field(repr=False)
    link: OAuthLinkContext | None = None


class OAuthStateStore:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    @staticmethod
    def key(provider: OAuthProvider, kind: str, token: str) -> str:
        return f"pd:auth:oauth:{provider}:{kind}:{hash_token(token)}"

    async def _save(
        self, provider: OAuthProvider, kind: str, binding: str, payload: str, ttl: int
    ) -> str:
        token = generate_token()
        value = json.dumps({"binding": hash_token(binding), "payload": payload})
        try:
            if not await self.redis.set(self.key(provider, kind, token), value, ex=ttl, nx=True):
                raise unavailable()
        except RedisError:
            raise unavailable() from None
        return token

    async def _consume(
        self, provider: OAuthProvider, kind: str, token: str, binding: str | None
    ) -> str:
        if not binding or len(binding) > 256 or not token or len(token) > 256:
            raise self.invalid()
        try:
            value = await self.redis.eval(
                _CONSUME, 1, self.key(provider, kind, token), hash_token(binding)
            )
        except RedisError:
            raise unavailable() from None
        if value is None:
            raise self.invalid()
        try:
            payload = json.loads(value)["payload"]
            if not isinstance(payload, str):
                raise ValueError
            return payload
        except (ValueError, KeyError, TypeError):
            raise self.invalid() from None

    @staticmethod
    def invalid() -> AppError:
        return AppError(400, "OAUTH_OPERATION_INVALID", "Запрос входа недействителен или устарел")

    async def begin(
        self, provider: OAuthProvider, binding: str, *, link: OAuthLinkContext | None = None
    ) -> tuple[str, OAuthState]:
        operation = OAuthState(verifier=generate_token(), nonce=generate_token(), link=link)
        state = await self._save(provider, "state", binding, operation.model_dump_json(), STATE_TTL)
        return state, operation

    async def consume_state(
        self, provider: OAuthProvider, state: str, binding: str | None
    ) -> OAuthState:
        payload = await self._consume(provider, "state", state, binding)
        try:
            return OAuthState.model_validate_json(payload)
        except ValidationError:
            raise self.invalid() from None

    async def complete_code(
        self,
        provider: OAuthProvider,
        binding: str,
        identity: OAuthIdentity,
        *,
        link: OAuthLinkContext | None = None,
    ) -> str:
        if link is not None:
            completion = OAuthLinkCompletion(identity=identity, link=link)
            return await self._save(
                provider, "link-complete", binding, completion.model_dump_json(), COMPLETION_TTL
            )
        return await self._save(
            provider, "complete", binding, identity.model_dump_json(), COMPLETION_TTL
        )

    async def consume_code(
        self, provider: OAuthProvider, code: str, binding: str | None
    ) -> OAuthIdentity:
        payload = await self._consume(provider, "complete", code, binding)
        try:
            return OAuthIdentity.model_validate_json(payload)
        except ValidationError:
            # A ticket from an older deployment cannot authorize registration.
            raise self.invalid() from None

    async def consume_link_code(
        self, provider: OAuthProvider, code: str, binding: str | None
    ) -> OAuthLinkCompletion:
        payload = await self._consume(provider, "link-complete", code, binding)
        try:
            return OAuthLinkCompletion.model_validate_json(payload)
        except ValidationError:
            raise self.invalid() from None
