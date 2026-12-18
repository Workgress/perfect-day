from collections.abc import Awaitable, Callable
from datetime import date
from uuid import UUID

from app.core.errors import AppError
from app.core.security import AuthContext, validate_authentication_state
from app.core.time import Clock
from app.modules.auth.repository import AuthRepository
from app.modules.calendar_integrations.models import CalendarConnection
from app.modules.calendar_integrations.repository import CalendarEventData, CalendarRepository
from app.modules.calendar_integrations.yandex import (
    YandexCalendarClient,
    YandexCalendarSummary,
    YandexCredentials,
)


class YandexCalendarService:
    def __init__(
        self, repository: CalendarRepository, client: YandexCalendarClient, clock: Clock
    ) -> None:
        self.repository = repository
        self.client = client
        self.clock = clock

    async def connect(
        self, context: AuthContext, credentials: YandexCredentials
    ) -> CalendarConnection:
        try:
            principal = await self.client.principal(credentials)
            await self.client.calendars(credentials, principal)
        except AppError as error:
            if error.body.code == "CALENDAR_RECONNECT_REQUIRED":
                raise AppError(
                    400,
                    "CALENDAR_INVALID_CREDENTIALS",
                    "Проверьте логин и пароль приложения Яндекса.",
                ) from None
            raise
        async with self.repository.session.begin():
            auth = AuthRepository(self.repository.session)
            user = await auth.lock_user(context.user.id)
            device = await auth.lock_session(context.session_id, context.user.id)
            validate_authentication_state(user, device, self.clock.now())
            return await self.repository.save_connection(
                context.user.id, "yandex", principal, credentials.storage()
            )

    async def calendars(self, user_id: UUID) -> list[YandexCalendarSummary]:
        return await self._read(user_id, self.client.calendars)

    async def events(
        self,
        user_id: UUID,
        calendar: YandexCalendarSummary,
        from_date: date,
        to_date: date,
        timezone: str,
    ) -> list[CalendarEventData]:
        async def read(credentials: YandexCredentials, _principal: str) -> list[CalendarEventData]:
            return await self.client.events(credentials, calendar, from_date, to_date, timezone)

        return await self._read(user_id, read)

    async def _read[T](
        self, user_id: UUID, operation: Callable[[YandexCredentials, str], Awaitable[T]]
    ) -> T:
        async with self.repository.session.begin():
            connection = await self.repository.connection(user_id, "yandex", for_update=True)
            if connection is None:
                raise AppError(404, "CALENDAR_CONNECTION_NOT_FOUND", "Подключите Яндекс Календарь.")
            if connection.needs_reconnect:
                raise AppError(
                    409, "CALENDAR_RECONNECT_REQUIRED", "Переподключите Яндекс Календарь."
                )
            stored = await self.repository.credentials(user_id, "yandex")
            try:
                credentials = YandexCredentials.model_validate(
                    {field: value.get_secret_value() for field, value in (stored or {}).items()}
                )
            except ValueError:
                raise AppError(
                    409, "CALENDAR_RECONNECT_REQUIRED", "Переподключите Яндекс Календарь."
                ) from None
            connection_id, principal = connection.id, connection.account_id
        try:
            return await operation(credentials, principal)
        except AppError as error:
            if error.body.code == "CALENDAR_RECONNECT_REQUIRED":
                async with self.repository.session.begin():
                    current = await self.repository.connection(user_id, "yandex", for_update=True)
                    if (
                        current is not None
                        and current.id == connection_id
                        and (await self.repository.credentials(user_id, "yandex") == stored)
                    ):
                        current.needs_reconnect = True
            raise
