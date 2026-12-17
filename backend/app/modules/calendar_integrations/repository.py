"""Calendar persistence scoped to the owner; callers own the transaction."""

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Uuid,
    and_,
    any_,
    bindparam,
    delete,
    func,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager

from app.core.errors import AppError
from app.core.time import to_utc
from app.modules.calendar_integrations.credentials import CalendarCredentialCipher
from app.modules.calendar_integrations.models import (
    CalendarConnection,
    CalendarProvider,
    ImportedCalendarEvent,
)
from app.modules.users.models import User


@dataclass(frozen=True, slots=True, kw_only=True)
class CalendarEventData:
    calendar_id: str
    event_id: str
    title: str
    is_busy: bool
    occurrence_id: str | None = None
    start_at: datetime | None = None
    end_at: datetime | None = None
    start_date: date | None = None
    end_date: date | None = None

    def __post_init__(self) -> None:
        if self.start_at is not None:
            object.__setattr__(self, "start_at", to_utc(self.start_at))
        if self.end_at is not None:
            object.__setattr__(self, "end_at", to_utc(self.end_at))

    @property
    def source_key(self) -> tuple[str, str, str | None]:
        return self.calendar_id, self.event_id, self.occurrence_id


def _overlaps(
    start_at: datetime, end_at: datetime, start_date: date, end_date: date
) -> ColumnElement[bool]:
    event = ImportedCalendarEvent
    return or_(
        and_(event.start_at < to_utc(end_at), event.end_at > to_utc(start_at)),
        and_(event.start_date < end_date, event.end_date > start_date),
    )


class CalendarRepository:
    def __init__(self, session: AsyncSession, credential_key: SecretStr | None = None) -> None:
        self.session = session
        self._cipher = CalendarCredentialCipher(credential_key) if credential_key else None

    def _require_cipher(self) -> CalendarCredentialCipher:
        if self._cipher is None:
            raise AppError(
                503, "CALENDAR_INTEGRATION_UNAVAILABLE", "Подключение календарей недоступно."
            )
        return self._cipher

    async def connections(self, user_id: UUID) -> list[CalendarConnection]:
        statement = (
            select(CalendarConnection)
            .where(CalendarConnection.user_id == user_id)
            .order_by(CalendarConnection.provider)
        )
        return list(await self.session.scalars(statement))

    async def connection(
        self, user_id: UUID, provider: CalendarProvider, *, for_update: bool = False
    ) -> CalendarConnection | None:
        statement = select(CalendarConnection).where(
            CalendarConnection.user_id == user_id, CalendarConnection.provider == provider
        )
        if for_update:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return await self.session.scalar(statement)

    async def save_connection(
        self,
        user_id: UUID,
        provider: CalendarProvider,
        account_id: str,
        credentials: Mapping[str, SecretStr],
    ) -> CalendarConnection:
        encrypted = self._require_cipher().encrypt(
            (str(user_id), provider, account_id), credentials
        )
        statement = insert(CalendarConnection).values(
            user_id=user_id,
            provider=provider,
            account_id=account_id,
            encrypted_credentials=encrypted,
        )
        saved = await self.session.scalar(
            statement.on_conflict_do_update(
                index_elements=[CalendarConnection.user_id, CalendarConnection.provider],
                set_={
                    "encrypted_credentials": statement.excluded.encrypted_credentials,
                    "needs_reconnect": False,
                    "updated_at": func.now(),
                },
                where=CalendarConnection.account_id == statement.excluded.account_id,
            )
            .returning(CalendarConnection)
            .execution_options(populate_existing=True)
        )
        if saved is None:
            raise AppError(
                409, "CALENDAR_ACCOUNT_ALREADY_CONNECTED", "Сначала отключите текущий календарь."
            )
        return saved

    async def credentials(
        self, user_id: UUID, provider: CalendarProvider
    ) -> dict[str, SecretStr] | None:
        row = (
            await self.session.execute(
                select(
                    CalendarConnection.account_id, CalendarConnection.encrypted_credentials
                ).where(
                    CalendarConnection.user_id == user_id, CalendarConnection.provider == provider
                )
            )
        ).one_or_none()
        if row is None:
            return None
        return self._require_cipher().decrypt(
            (str(user_id), provider, row.account_id), row.encrypted_credentials
        )

    async def delete_connection(self, user_id: UUID, provider: CalendarProvider) -> bool:
        # Serialize changes to imported occupancy with task placement and replanning.
        await self.session.scalar(select(User.id).where(User.id == user_id).with_for_update())
        statement = (
            delete(CalendarConnection)
            .where(CalendarConnection.user_id == user_id, CalendarConnection.provider == provider)
            .returning(CalendarConnection.id)
        )
        return await self.session.scalar(statement) is not None

    async def upsert_events(
        self, user_id: UUID, connection_id: UUID, events: Sequence[CalendarEventData]
    ) -> list[ImportedCalendarEvent]:
        owned_connection = await self.session.scalar(
            select(CalendarConnection.id)
            .where(CalendarConnection.id == connection_id, CalendarConnection.user_id == user_id)
            .with_for_update()
        )
        if owned_connection is None:
            raise AppError(
                404, "CALENDAR_CONNECTION_NOT_FOUND", "Подключение календаря не найдено."
            )
        if not events:
            return []
        by_source = {event.source_key: event for event in events}
        statement = insert(ImportedCalendarEvent)
        columns = ("title", "is_busy", "start_at", "end_at", "start_date", "end_date")
        incoming = {column: getattr(statement.excluded, column) for column in columns}
        current = tuple_(*(getattr(ImportedCalendarEvent, column) for column in columns))
        upsert = statement.on_conflict_do_update(
            constraint="uq_imported_calendar_events_source",
            set_={**incoming, "updated_at": func.now()},
            where=current.is_distinct_from(tuple_(*incoming.values())),
        ).returning(ImportedCalendarEvent)
        return list(
            await self.session.scalars(
                upsert,
                [{"connection_id": connection_id, **asdict(event)} for event in by_source.values()],
                execution_options={"populate_existing": True, "render_nulls": True},
            )
        )

    async def reconcile_events(
        self,
        user_id: UUID,
        connection_id: UUID,
        calendar_ids: Sequence[str],
        events: Sequence[CalendarEventData],
        *,
        start_at: datetime,
        end_at: datetime,
        start_date: date,
        end_date: date,
    ) -> tuple[int, int, datetime]:
        upserted = await self.upsert_events(user_id, connection_id, events)
        incoming = {item.source_key for item in events}
        event = ImportedCalendarEvent
        rows = await self.session.execute(
            select(event.id, event.calendar_id, event.event_id, event.occurrence_id).where(
                event.connection_id == connection_id,
                event.calendar_id.in_(calendar_ids),
                _overlaps(start_at, end_at, start_date, end_date),
            )
        )
        stale = [
            row_id
            for row_id, calendar_id, event_id, occurrence_id in rows
            if (calendar_id, event_id, occurrence_id) not in incoming
        ]
        if stale:
            await self.session.execute(
                delete(event).where(event.id == any_(bindparam("stale", stale, type_=ARRAY(Uuid))))
            )
        imported_at = await self.session.scalar(
            update(CalendarConnection)
            .where(CalendarConnection.id == connection_id)
            .values(last_imported_at=func.clock_timestamp())
            .returning(CalendarConnection.last_imported_at)
        )
        assert imported_at is not None
        return len(upserted), len(stale), imported_at

    async def events_for_period(
        self,
        user_id: UUID,
        *,
        start_at: datetime,
        end_at: datetime,
        start_date: date,
        end_date: date,
    ) -> list[ImportedCalendarEvent]:
        event = ImportedCalendarEvent
        statement = (
            select(event)
            .join(event.connection)
            .options(contains_eager(event.connection).load_only(CalendarConnection.provider))
            .where(
                CalendarConnection.user_id == user_id,
                _overlaps(start_at, end_at, start_date, end_date),
            )
            .order_by(event.start_date, event.start_at, event.id)
        )
        return list(await self.session.scalars(statement))
