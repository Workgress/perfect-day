from datetime import date, datetime, timedelta
from typing import Protocol
from uuid import UUID

from app.core.errors import AppError
from app.core.security import AuthContext, validate_authentication_state
from app.core.time import Clock, local_day_bounds, parse_timezone
from app.modules.auth.repository import AuthRepository
from app.modules.calendar_integrations.google import GoogleCalendarSummary
from app.modules.calendar_integrations.import_schemas import (
    CalendarImportRequest,
    CalendarImportResult,
)
from app.modules.calendar_integrations.models import CalendarProvider
from app.modules.calendar_integrations.repository import CalendarEventData, CalendarRepository
from app.modules.calendar_integrations.yandex import YandexCalendarSummary
from app.modules.users.repository import ProfileRepository


class CalendarSource[Calendar: GoogleCalendarSummary | YandexCalendarSummary](Protocol):
    async def calendars(self, user_id: UUID) -> list[Calendar]: ...

    async def events(
        self, user_id: UUID, calendar: Calendar, from_date: date, to_date: date, timezone: str
    ) -> list[CalendarEventData]: ...


class CalendarImportService:
    def __init__(self, repository: CalendarRepository, clock: Clock) -> None:
        self.repository = repository
        self.clock = clock
        self.profiles = ProfileRepository(repository.session)
        self.auth = AuthRepository(repository.session)

    async def run[Calendar: GoogleCalendarSummary | YandexCalendarSummary](
        self,
        context: AuthContext,
        provider: CalendarProvider,
        source: CalendarSource[Calendar],
        request: CalendarImportRequest,
    ) -> CalendarImportResult:
        user_id = context.user.id
        async with self.repository.session.begin():
            connection = await self.repository.connection(user_id, provider)
            if connection is None:
                raise AppError(
                    404, "CALENDAR_CONNECTION_NOT_FOUND", "Сначала подключите календарь."
                )
            connection_id, previous_import = connection.id, connection.last_imported_at
            timezone = await self._timezone(user_id)

        start_at, end_at = _import_bounds(request, timezone)
        available = {calendar.id: calendar for calendar in await source.calendars(user_id)}
        if any(calendar_id not in available for calendar_id in request.calendar_ids):
            raise AppError(404, "CALENDAR_NOT_FOUND", "Выберите календари из доступного списка.")
        events = []
        for calendar_id in request.calendar_ids:
            events.extend(
                await source.events(
                    user_id, available[calendar_id], request.from_date, request.to_date, timezone
                )
            )
        by_source = {event.source_key: event for event in events}

        async with self.repository.session.begin():
            user = await self.auth.lock_user(user_id)
            device = await self.auth.lock_session(context.session_id, user_id)
            validate_authentication_state(user, device, self.clock.now())
            if await self._timezone(user_id) != timezone:
                raise AppError(
                    409, "CALENDAR_TIMEZONE_CHANGED", "Часовой пояс изменился. Повторите импорт."
                )
            connection = await self.repository.connection(user_id, provider, for_update=True)
            if connection is None or connection.id != connection_id:
                raise AppError(
                    409, "CALENDAR_CONNECTION_CHANGED", "Подключение изменилось. Повторите импорт."
                )
            if connection.needs_reconnect:
                raise AppError(409, "CALENDAR_RECONNECT_REQUIRED", "Переподключите календарь.")
            if connection.last_imported_at != previous_import:
                raise AppError(
                    409, "CALENDAR_IMPORT_CONFLICT", "Другой импорт завершился. Повторите импорт."
                )
            upserted, removed, imported_at = await self.repository.reconcile_events(
                user_id,
                connection_id,
                request.calendar_ids,
                list(by_source.values()),
                start_at=start_at,
                end_at=end_at,
                start_date=request.from_date,
                end_date=request.to_date + timedelta(days=1),
            )
        return CalendarImportResult(
            provider=provider,
            imported_at=imported_at,
            events_received=len(by_source),
            events_upserted=upserted,
            events_removed=removed,
        )

    async def _timezone(self, user_id: UUID) -> str:
        profile = await self.profiles.get(user_id)
        return "UTC" if profile is None else profile.timezone


def _import_bounds(request: CalendarImportRequest, timezone: str) -> tuple[datetime, datetime]:
    try:
        zone = parse_timezone(timezone)
        start_at, _ = local_day_bounds(request.from_date, zone)
        _, end_at = local_day_bounds(request.to_date, zone)
    except (ValueError, OverflowError):
        raise AppError(422, "VALIDATION_ERROR", "Выберите допустимые даты импорта.") from None
    return start_at, end_at
