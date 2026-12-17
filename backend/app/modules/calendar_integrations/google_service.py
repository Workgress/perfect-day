from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from pydantic import SecretStr

from app.core.errors import AppError
from app.core.security import AuthContext, validate_authentication_state
from app.core.time import Clock
from app.modules.auth.repository import AuthRepository
from app.modules.calendar_integrations.google import (
    GoogleAccessRejected,
    GoogleCalendarClient,
    GoogleCalendarSummary,
    GoogleCredentials,
    reconnect_required,
)
from app.modules.calendar_integrations.google_oauth_state import GoogleCalendarExchange
from app.modules.calendar_integrations.models import CalendarConnection
from app.modules.calendar_integrations.repository import CalendarEventData, CalendarRepository


@dataclass(frozen=True, slots=True)
class GoogleAccess:
    connection_id: UUID
    token: SecretStr


class GoogleCalendarService:
    def __init__(
        self, repository: CalendarRepository, client: GoogleCalendarClient, clock: Clock
    ) -> None:
        self.repository = repository
        self.client = client
        self.clock = clock

    async def connect(
        self, context: AuthContext, exchange: GoogleCalendarExchange
    ) -> CalendarConnection:
        account_id, credentials = await self.client.exchange(exchange, self.clock.now())
        async with self.repository.session.begin():
            auth = AuthRepository(self.repository.session)
            user = await auth.lock_user(context.user.id)
            device = await auth.lock_session(context.session_id, context.user.id)
            validate_authentication_state(user, device, self.clock.now())
            return await self.repository.save_connection(
                context.user.id, "google", account_id, credentials.storage()
            )

    async def calendars(self, user_id: UUID) -> list[GoogleCalendarSummary]:
        return await self._read(user_id, self.client.calendars)

    async def events(
        self,
        user_id: UUID,
        calendar: GoogleCalendarSummary,
        from_date: date,
        to_date: date,
        timezone: str,
    ) -> list[CalendarEventData]:
        async def read(access: SecretStr) -> list[CalendarEventData]:
            return await self.client.events(access, calendar, from_date, to_date, timezone)

        return await self._read(user_id, read)

    async def _read[T](self, user_id: UUID, operation: Callable[[SecretStr], Awaitable[T]]) -> T:
        access = await self._access(user_id)
        try:
            return await operation(access.token)
        except GoogleAccessRejected as rejected:
            if not rejected.refresh:
                await self._require_reconnect(user_id, access)
                raise reconnect_required() from None
        refreshed = await self._access(user_id, rejected=access)
        try:
            return await operation(refreshed.token)
        except GoogleAccessRejected:
            await self._require_reconnect(user_id, refreshed)
            raise reconnect_required() from None

    async def _access(self, user_id: UUID, *, rejected: GoogleAccess | None = None) -> GoogleAccess:
        async with self.repository.session.begin():
            connection = await self.repository.connection(user_id, "google", for_update=True)
            if connection is None:
                raise AppError(404, "CALENDAR_CONNECTION_NOT_FOUND", "Подключите Google Календарь.")
            if rejected is not None and connection.id != rejected.connection_id:
                raise AppError(
                    409, "CALENDAR_CONNECTION_CHANGED", "Подключение изменилось. Повторите запрос."
                )
            if connection.needs_reconnect:
                raise reconnect_required()
            try:
                stored = await self.repository.credentials(user_id, "google")
                if stored is None:
                    raise reconnect_required()
                credentials = GoogleCredentials.from_storage(stored)
                now = self.clock.now()
                if credentials.expires_at <= now + timedelta(seconds=30) or (
                    rejected is not None and rejected.token == credentials.access_token
                ):
                    credentials = await self.client.refresh(credentials, now)
                    await self.repository.save_connection(
                        user_id, "google", connection.account_id, credentials.storage()
                    )
                return GoogleAccess(connection.id, credentials.access_token)
            except AppError as exc:
                if exc.body.code != "CALENDAR_RECONNECT_REQUIRED":
                    raise
                connection.needs_reconnect = True
        # Commit the disconnected status before returning the error to the caller.
        raise reconnect_required()

    async def _require_reconnect(self, user_id: UUID, access: GoogleAccess) -> None:
        async with self.repository.session.begin():
            connection = await self.repository.connection(user_id, "google", for_update=True)
            if connection is None or connection.id != access.connection_id:
                return
            stored = await self.repository.credentials(user_id, "google")
            if stored is not None and stored.get("access_token") == access.token:
                connection.needs_reconnect = True
