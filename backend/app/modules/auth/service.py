from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.core.rate_limit import AuthRateLimiter, unavailable
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    AuthContext,
    authentication_required,
    create_access_token,
    generate_token,
    hash_password,
    hash_token,
    validate_authentication_state,
    verify_password,
)
from app.modules.auth.delivery import VerificationPublisher, VerificationPublishError
from app.modules.auth.models import AuthSession, EmailTokenPurpose
from app.modules.auth.oauth_provider import OAuthIdentity
from app.modules.auth.oauth_state import OAuthLinkCompletion
from app.modules.auth.repository import AuthRepository
from app.modules.auth.schemas import LoginMethods


@dataclass(frozen=True)
class IssuedSession:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: datetime
    expires_in: int


class AuthService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        limiter: AuthRateLimiter,
        publisher: VerificationPublisher,
        password_publisher: VerificationPublisher,
    ) -> None:
        self.session = session
        self.repository = AuthRepository(session)
        self.settings = settings
        self.limiter = limiter
        self.publisher = publisher
        self.password_publisher = password_publisher

    async def _issue_session(
        self,
        user_id: UUID,
        now: datetime,
        ip: str | None,
        user_agent: str | None,
    ) -> IssuedSession:
        expires_at = now + timedelta(days=self.settings.refresh_ttl_days)
        refresh_token = generate_token()
        device = await self.repository.create_session(
            user_id, hash_token(refresh_token), now, expires_at, ip, user_agent
        )
        return IssuedSession(
            access_token=create_access_token(user_id, device.id, self.settings, now=now),
            refresh_token=refresh_token,
            expires_at=expires_at,
            expires_in=self.settings.access_ttl_min * 60,
        )

    async def _lock_context(self, context: AuthContext) -> AuthSession:
        user = await self.repository.lock_user(context.user.id)
        device = await self.repository.lock_session(context.session_id, context.user.id)
        validate_authentication_state(user, device, datetime.now(UTC))
        if device is None:
            raise authentication_required()
        return device

    async def _publish(self, email: str, token: str, expires_at: datetime, lease: str) -> None:
        try:
            await self.publisher.publish(email, token, expires_at)
        except VerificationPublishError:
            await self.limiter.release_verification_cooldown(email, lease)
            raise unavailable() from None

    async def register(self, email: str, password: str) -> None:
        password_hash = await hash_password(password)
        async with self.session.begin():
            user = await self.repository.create_user(email, password_hash)
            if user is None:
                raise AppError(409, "EMAIL_ALREADY_EXISTS", "Аккаунт с этой почтой уже существует")
            lease = await self.limiter.start_verification_cooldown(email, initial=True)
            now = datetime.now(UTC)
            expires_at = now + timedelta(hours=self.settings.email_verification_ttl_hours)
            token = generate_token()
            await self.repository.add_email_token(user.id, hash_token(token), now, expires_at)
        await self._publish(email, token, expires_at, lease)

    async def resend_verification(self, email: str) -> None:
        lease = await self.limiter.start_verification_cooldown(email)
        async with self.session.begin():
            user = await self.repository.lock_user_by_email(email)
            if user is None or not user.is_active or user.deleted_at or user.is_email_verified:
                return
            if user.password_hash is None:
                # Provider-only accounts cannot be claimed via an unverified mailbox.
                return
            now = datetime.now(UTC)
            expires_at = now + timedelta(hours=self.settings.email_verification_ttl_hours)
            token = generate_token()
            await self.repository.invalidate_email_tokens(user.id, now)
            await self.repository.add_email_token(user.id, hash_token(token), now, expires_at)
        await self._publish(email, token, expires_at, lease)

    async def verify_email(
        self,
        token: str,
        ip: str | None,
        user_agent: str | None,
    ) -> IssuedSession:
        if self.settings.jwt_secret is None:
            raise unavailable()
        digest = hash_token(token)
        async with self.session.begin():
            user_id = await self.repository.email_token_owner(digest)
            user = await self.repository.lock_user(user_id) if user_id is not None else None
            email_token = await self.repository.lock_email_token(digest)
            now = datetime.now(UTC)
            if (
                user is None
                or not user.is_active
                or user.deleted_at is not None
                or user.is_email_verified
                or user.password_hash is None
                or email_token is None
                or email_token.pending_email is not None
                or email_token.used_at is not None
                or email_token.expires_at <= now
            ):
                raise AppError(400, "INVALID_EMAIL_TOKEN", "Ссылка недействительна или устарела")
            await self.repository.invalidate_email_tokens(user.id, now)
            user.is_email_verified = True
            user.oauth_verification_binding_hash = None
            issued = await self._issue_session(user.id, now, ip, user_agent)
        return issued

    async def login(
        self,
        email: str,
        password: str,
        ip: str | None,
        user_agent: str | None,
    ) -> IssuedSession:
        if self.settings.jwt_secret is None:
            raise unavailable()
        async with self.session.begin():
            user = await self.repository.lock_user_by_email(email)
            password_hash = user.password_hash if user is not None else DUMMY_PASSWORD_HASH
            valid_password = await verify_password(password, password_hash)
            if (
                not valid_password
                or user is None
                or not user.is_active
                or user.deleted_at is not None
            ):
                raise AppError(401, "INVALID_CREDENTIALS", "Неверный email или пароль")
            if not user.is_email_verified:
                raise AppError(403, "EMAIL_NOT_VERIFIED", "Подтвердите email")
            issued = await self._issue_session(user.id, datetime.now(UTC), ip, user_agent)
        return issued

    async def oauth_login(
        self,
        provider: str,
        identity: OAuthIdentity,
        ip: str | None,
        user_agent: str | None,
    ) -> IssuedSession:
        """Sign in by stable identity, or atomically create an account on first login."""
        if self.settings.jwt_secret is None:
            raise unavailable()
        async with self.session.begin():
            await self.repository.lock_external_identity(provider, identity.subject)
            user_id = await self.repository.external_identity_owner(provider, identity.subject)
            if user_id is None:
                user = await self.repository.create_user(identity.email, None)
                if user is None:
                    raise AppError(
                        409,
                        "EMAIL_ALREADY_EXISTS",
                        "Аккаунт с этой почтой уже существует. "
                        "Войдите в него для привязки провайдера",
                    )
                user.is_email_verified = identity.email is not None and identity.email_verified
                await self.repository.add_external_identity(user.id, provider, identity.subject)
            else:
                user = await self.repository.lock_user(user_id)
                # A concurrent unlink may have committed while we waited on the user.
                if (
                    await self.repository.external_identity_owner(provider, identity.subject)
                    != user_id
                ):
                    raise authentication_required()
            if user is None or not user.is_active or user.deleted_at is not None:
                raise authentication_required()
            if not user.can_use_session:
                raise AppError(403, "EMAIL_NOT_VERIFIED", "Подтвердите email")
            now = datetime.now(UTC)
            if user.oauth_verification_binding_hash is not None:
                # Retire pending verification links issued before direct OAuth sign-in.
                await self.repository.invalidate_email_tokens(user.id, now)
                user.oauth_verification_binding_hash = None
            return await self._issue_session(user.id, now, ip, user_agent)

    async def link_oauth(
        self, context: AuthContext, provider: str, completion: OAuthLinkCompletion
    ) -> None:
        if (
            completion.link.user_id != context.user.id
            or completion.link.session_id != context.session_id
        ):
            raise AppError(
                403,
                "OAUTH_LINK_CONTEXT_MISMATCH",
                "Начните привязку заново из текущего аккаунта",
            )
        async with self.session.begin():
            # Use the same lock order as OAuth registration/login before user/session locks.
            await self.repository.lock_external_identity(provider, completion.identity.subject)
            await self._lock_context(context)
            owner = await self.repository.external_identity_owner(
                provider, completion.identity.subject
            )
            if owner is not None and owner != context.user.id:
                raise AppError(
                    409,
                    "OAUTH_IDENTITY_ALREADY_LINKED",
                    "Аккаунт провайдера уже привязан к другому пользователю",
                )
            if owner is None:
                await self.repository.add_external_identity(
                    context.user.id, provider, completion.identity.subject
                )

    def _available_providers(self) -> list[str]:
        return [
            name
            for name in ("google", "yandex", "vk")
            if getattr(self.settings, f"{name}_oauth_client_id")
            and getattr(self.settings, f"{name}_oauth_redirect_uri")
        ]

    async def login_methods(self, context: AuthContext) -> LoginMethods:
        async with self.session.begin():
            await self._lock_context(context)
            user = context.user
            return LoginMethods(
                email=user.email,
                email_verified=user.is_email_verified,
                has_password=user.password_hash is not None,
                providers=sorted(await self.repository.providers(user.id)),
                available=self._available_providers(),
            )

    async def unlink_provider(self, context: AuthContext, provider: str) -> None:
        async with self.session.begin():
            await self._lock_context(context)
            user = context.user
            linked = await self.repository.providers(user.id)
            if provider not in linked:
                return
            password_login = user.email and user.is_email_verified and user.password_hash
            remaining = (linked - {provider}).intersection(self._available_providers())
            if not password_login and not remaining:
                raise AppError(409, "LAST_LOGIN_METHOD", "Сначала добавьте другой способ входа")
            await self.repository.remove_provider(user.id, provider)

    async def request_email_link(self, context: AuthContext, email: str) -> None:
        await self.limiter.enforce("link-email", str(context.user.id), 5, 3600)
        async with self.session.begin():
            await self._lock_context(context)
            user = context.user
            if user.is_email_verified or user.password_hash is not None:
                raise AppError(409, "EMAIL_ALREADY_VERIFIED", "Почта уже подтверждена")
            if await self.repository.email_taken(email, user.id):
                raise AppError(409, "EMAIL_ALREADY_EXISTS", "Эта почта уже занята")
            lease = await self.limiter.start_verification_cooldown(email)
            now = datetime.now(UTC)
            expires_at = now + timedelta(hours=self.settings.email_verification_ttl_hours)
            token = "link." + generate_token()
            await self.repository.invalidate_email_tokens(user.id, now)
            await self.repository.add_email_token(
                user.id, hash_token(token), now, expires_at, pending_email=email
            )
        await self._publish(email, token, expires_at, lease)

    async def confirm_email_link(self, context: AuthContext, token: str) -> None:
        async with self.session.begin():
            await self._lock_context(context)
            user = context.user
            ticket = await self.repository.lock_email_token(hash_token(token))
            now = datetime.now(UTC)
            if (
                ticket is None
                or ticket.user_id != user.id
                or not ticket.pending_email
                or ticket.used_at is not None
                or ticket.expires_at <= now
                or user.is_email_verified
                or user.password_hash is not None
            ):
                raise AppError(
                    400, "INVALID_EMAIL_TOKEN", "Ссылка устарела или относится к другому аккаунту"
                )
            user.email = ticket.pending_email
            user.is_email_verified = True
            ticket.used_at = now
            try:
                await self.session.flush()
            except IntegrityError as exc:
                if getattr(exc.orig, "sqlstate", None) != "23505":
                    raise
                raise AppError(409, "EMAIL_ALREADY_EXISTS", "Эта почта уже занята") from None

    async def refresh(
        self,
        token: str | None,
        ip: str | None,
        user_agent: str | None,
    ) -> IssuedSession:
        if not token or len(token) > 256:
            raise AppError(401, "INVALID_REFRESH_TOKEN", "Сессия недействительна")
        if self.settings.jwt_secret is None:
            raise unavailable()
        digest = hash_token(token)
        issued: IssuedSession | None = None
        async with self.session.begin():
            owner = await self.repository.refresh_owner(digest)
            if owner is None:
                raise AppError(401, "INVALID_REFRESH_TOKEN", "Сессия недействительна")
            user_id, session_id = owner
            user = await self.repository.lock_user(user_id)
            device = await self.repository.lock_session(session_id, user_id)
            previous = await self.repository.lock_refresh_token(digest)
            now = datetime.now(UTC)
            if (
                previous is not None
                and device is not None
                and previous.session_id == device.id
                and previous.used_at is not None
            ):
                if device.revoked_at is None:
                    device.revoked_at = now
            elif (
                user is not None
                and user.is_active
                and user.deleted_at is None
                and user.can_use_session
                and device is not None
                and device.revoked_at is None
                and device.expires_at > now
                and previous is not None
                and previous.session_id == device.id
                and previous.expires_at > now
            ):
                replacement = generate_token()
                await self.repository.rotate_refresh_token(
                    previous, hash_token(replacement), now, device.expires_at
                )
                device.last_used_at = now
                if ip is not None:
                    device.ip = ip
                if user_agent is not None:
                    device.user_agent = user_agent
                issued = IssuedSession(
                    access_token=create_access_token(user_id, device.id, self.settings, now=now),
                    refresh_token=replacement,
                    expires_at=device.expires_at,
                    expires_in=self.settings.access_ttl_min * 60,
                )
        if issued is None:
            raise AppError(401, "INVALID_REFRESH_TOKEN", "Сессия недействительна")
        return issued

    async def logout(self, token: str | None) -> None:
        if not token or len(token) > 256:
            return
        async with self.session.begin():
            owner = await self.repository.refresh_owner(hash_token(token))
            if owner is None:
                return
            user_id, session_id = owner
            user = await self.repository.lock_user(user_id)
            if user is None:
                return
            device = await self.repository.lock_session(session_id, user_id)
            if device is not None and device.revoked_at is None:
                device.revoked_at = datetime.now(UTC)

    async def logout_all(self, context: AuthContext) -> None:
        async with self.session.begin():
            await self._lock_context(context)
            await self.repository.revoke_all_sessions(context.user.id, datetime.now(UTC))

    async def sessions(self, context: AuthContext) -> list[AuthSession]:
        async with self.session.begin():
            await self._lock_context(context)
            devices = await self.repository.active_sessions(context.user.id, datetime.now(UTC))
        return devices

    async def revoke_session(self, context: AuthContext, session_id: UUID) -> bool:
        async with self.session.begin():
            await self._lock_context(context)
            device = await self.repository.lock_session(session_id, context.user.id)
            if device is None:
                raise AppError(404, "SESSION_NOT_FOUND", "Сессия не найдена")
            if device.revoked_at is None:
                device.revoked_at = datetime.now(UTC)
        return session_id == context.session_id

    async def forgot_password(self, email: str) -> None:
        async with self.session.begin():
            user = await self.repository.lock_user_by_email(email)
            if user is None or not user.is_active or user.deleted_at or not user.is_email_verified:
                return
            now = datetime.now(UTC)
            expires_at = now + timedelta(minutes=self.settings.password_reset_ttl_min)
            token = generate_token()
            await self.repository.invalidate_email_tokens(
                user.id, now, EmailTokenPurpose.RESET_PASSWORD
            )
            await self.repository.add_email_token(
                user.id, hash_token(token), now, expires_at, EmailTokenPurpose.RESET_PASSWORD
            )
        try:
            await self.password_publisher.publish(email, token, expires_at)
        except VerificationPublishError:
            raise unavailable() from None

    async def reset_password(self, token: str, new_password: str) -> None:
        digest = hash_token(token)
        purpose = EmailTokenPurpose.RESET_PASSWORD
        async with self.session.begin():
            user_id = await self.repository.email_token_owner(digest, purpose)
            user = await self.repository.lock_user(user_id) if user_id is not None else None
            email_token = await self.repository.lock_email_token(digest, purpose)
            now = datetime.now(UTC)
            if (
                user is None
                or not user.is_active
                or user.deleted_at is not None
                or not user.is_email_verified
                or email_token is None
                or email_token.pending_email is not None
                or email_token.used_at is not None
                or email_token.expires_at <= now
            ):
                raise AppError(400, "INVALID_EMAIL_TOKEN", "Ссылка недействительна или устарела")
            user.password_hash = await hash_password(new_password)
            await self.repository.invalidate_email_tokens(user.id, now, purpose)
            await self.repository.revoke_all_sessions(user.id, now)

    async def change_password(
        self, context: AuthContext, old_password: str, new_password: str
    ) -> None:
        async with self.session.begin():
            await self._lock_context(context)
            if not await verify_password(old_password, context.user.password_hash):
                raise AppError(400, "INVALID_CURRENT_PASSWORD", "Неверный текущий пароль")
            context.user.password_hash = await hash_password(new_password)
            now = datetime.now(UTC)
            await self.repository.invalidate_email_tokens(
                context.user.id, now, EmailTokenPurpose.RESET_PASSWORD
            )
            await self.repository.revoke_all_sessions(context.user.id, now)
