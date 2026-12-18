from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.modules.calendar_integrations.models import CalendarConnection, ImportedCalendarEvent
from app.modules.calendar_integrations.repository import CalendarEventData, CalendarRepository
from app.modules.users.models import User
from tests.db.factories import make_user

pytestmark = pytest.mark.docker
DAY = date(2026, 12, 17)
START = datetime(2026, 12, 17, 8, tzinfo=UTC)
END = START + timedelta(days=1)


@pytest.fixture
def calendars(session: AsyncSession) -> CalendarRepository:
    return CalendarRepository(session, SecretStr(Fernet.generate_key().decode("ascii")))


async def test_credentials_are_encrypted_and_reconnecting_preserves_the_connection(
    session: AsyncSession, calendars: CalendarRepository
) -> None:
    owner = await make_user(session)
    stranger = await make_user(session, "another@example.ru")
    secret = SecretStr("our-calendar-app-password")
    connection = await calendars.save_connection(
        owner.id, "yandex", "principal", {"password": secret}
    )
    raw = await session.scalar(
        select(CalendarConnection.encrypted_credentials).where(
            CalendarConnection.id == connection.id
        )
    )
    assert isinstance(raw, bytes) and secret.get_secret_value().encode() not in raw
    assert await calendars.credentials(owner.id, "yandex") == {"password": secret}
    assert await calendars.connection(stranger.id, "yandex") is None
    assert await calendars.credentials(stranger.id, "yandex") is None
    assert not await calendars.delete_connection(stranger.id, "yandex")

    next_secret = SecretStr("updated-calendar-app-password")
    connection.needs_reconnect = True
    await session.flush()
    reconnected = await calendars.save_connection(
        owner.id, "yandex", "principal", {"password": next_secret}
    )
    assert reconnected.id == connection.id and not reconnected.needs_reconnect
    assert await calendars.credentials(owner.id, "yandex") == {"password": next_secret}
    with pytest.raises(AppError) as error:
        await calendars.save_connection(
            owner.id, "yandex", "another-principal", {"password": secret}
        )
    assert error.value.body.code == "CALENDAR_ACCOUNT_ALREADY_CONNECTED"
    assert await calendars.credentials(owner.id, "yandex") == {"password": next_secret}


async def test_upsert_distinguishes_calendars_and_occurrences_and_updates_without_duplicates(
    session: AsyncSession, calendars: CalendarRepository
) -> None:
    owner = await make_user(session)
    stranger = await make_user(session, "another@example.ru")
    connection = await calendars.save_connection(
        owner.id, "google", "subject", {"refresh_token": SecretStr("refresh-token")}
    )
    start = datetime(2026, 12, 17, 14, tzinfo=timezone(timedelta(hours=5)))
    event = CalendarEventData(
        calendar_id="work",
        event_id="same-source-id",
        title="Встреча",
        is_busy=True,
        start_at=start,
        end_at=start + timedelta(minutes=30),
    )
    other_occurrence = replace(event, occurrence_id="2026-12-17T09:00:00Z")
    other_calendar = replace(event, calendar_id="personal")
    day_event = CalendarEventData(
        calendar_id="work",
        event_id="all-day",
        title="Выходной",
        is_busy=False,
        start_date=DAY,
        end_date=DAY + timedelta(days=1),
    )
    data = [event, event, other_occurrence, other_calendar, day_event]
    saved = await calendars.upsert_events(owner.id, connection.id, data)
    assert len(saved) == 4
    assert await calendars.upsert_events(owner.id, connection.id, data) == []

    original = next(
        row for row in saved if row.calendar_id == "work" and row.start_at and not row.occurrence_id
    )
    replacement = replace(event, title="Перенесена", start_at=start + timedelta(minutes=10))
    changed = await calendars.upsert_events(owner.id, connection.id, [replacement])
    assert len(changed) == 1 and changed[0].id == original.id and changed[0].title == "Перенесена"
    assert changed[0].start_at == datetime(2026, 12, 17, 9, 10, tzinfo=UTC)

    query = {
        "start_at": START,
        "end_at": END,
        "start_date": DAY,
        "end_date": DAY + timedelta(days=1),
    }
    assert len(await calendars.events_for_period(owner.id, **query)) == 4
    assert await calendars.events_for_period(stranger.id, **query) == []
    with pytest.raises(AppError) as error:
        await calendars.upsert_events(stranger.id, connection.id, [event])
    assert error.value.body.code == "CALENDAR_CONNECTION_NOT_FOUND"
    assert (
        await calendars.events_for_period(
            owner.id,
            start_at=END,
            end_at=END + timedelta(days=1),
            start_date=DAY + timedelta(days=1),
            end_date=DAY + timedelta(days=2),
        )
        == []
    )


@pytest.mark.parametrize(
    "interval",
    [
        {"start_at": START},
        {"start_date": DAY, "end_date": DAY},
        {"start_at": START, "end_at": END, "start_date": DAY, "end_date": DAY + timedelta(days=1)},
    ],
)
async def test_database_rejects_an_invalid_event_interval(
    session: AsyncSession, calendars: CalendarRepository, interval: dict
) -> None:
    owner = await make_user(session)
    connection = await calendars.save_connection(owner.id, "google", "subject", {})
    event = CalendarEventData(
        calendar_id="cal", event_id="event", title="Event", is_busy=False, **interval
    )
    with pytest.raises(IntegrityError, match="ck_imported_calendar_events_interval"):
        async with session.begin_nested():
            await calendars.upsert_events(owner.id, connection.id, [event])


async def test_disconnecting_and_deleting_the_owner_cascade_to_events(
    session: AsyncSession, calendars: CalendarRepository
) -> None:
    owner = await make_user(session)
    google = await calendars.save_connection(owner.id, "google", "subject", {})
    yandex = await calendars.save_connection(owner.id, "yandex", "principal", {})
    event = CalendarEventData(
        calendar_id="cal",
        event_id="event",
        title="Event",
        is_busy=True,
        start_at=START,
        end_at=END,
    )
    await calendars.upsert_events(owner.id, google.id, [event])
    await calendars.upsert_events(owner.id, yandex.id, [event])
    assert len(await calendars.connections(owner.id)) == 2
    assert await calendars.delete_connection(owner.id, "google")
    assert list(await session.scalars(select(ImportedCalendarEvent.connection_id))) == [yandex.id]
    await session.execute(delete(User).where(User.id == owner.id))
    assert await calendars.connections(owner.id) == []
    assert list(await session.scalars(select(ImportedCalendarEvent.id))) == []
