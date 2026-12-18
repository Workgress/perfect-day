from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.imported_events.models import ImportedEvent
from app.modules.imported_events.repository import ImportedEventRepository
from app.modules.planner.contracts import Interval
from app.modules.users.models import User
from tests.db.factories import make_user

pytestmark = pytest.mark.docker
START = datetime(2026, 12, 14, 8, tzinfo=UTC)
WINDOW = Interval(START, START + timedelta(hours=8))


async def test_busy_query_filters_owner_status_and_half_open_boundaries(
    session: AsyncSession,
) -> None:
    owner = await make_user(session)
    other = await make_user(session, f"{uuid4()}@example.ru")
    session.add_all(
        ImportedEvent(
            user_id=user_id,
            source_id="calendar",
            external_id=str(index),
            start_at=START + timedelta(hours=start),
            end_at=START + timedelta(hours=end),
            is_busy=busy,
            is_cancelled=cancelled,
        )
        for index, (user_id, start, end, busy, cancelled) in enumerate(
            (
                (owner.id, -1, 1, True, False),
                (owner.id, 0, 2, True, False),
                (owner.id, 2, 3, True, False),
                (owner.id, 7, 9, True, False),
                (owner.id, 3, 5, False, False),
                (owner.id, 4, 6, True, True),
                (other.id, 3, 7, True, False),
                (owner.id, -2, 0, True, False),
                (owner.id, 8, 10, True, False),
            )
        )
    )
    await session.flush()

    assert await ImportedEventRepository(session).busy_intervals(owner.id, WINDOW) == (
        Interval(START, START + timedelta(hours=3)),
        Interval(START + timedelta(hours=7), WINDOW.end),
    )


async def test_cancellation_and_time_updates_are_visible_on_next_read(
    session: AsyncSession,
) -> None:
    owner = await make_user(session)
    event = ImportedEvent(
        user_id=owner.id,
        source_id="calendar",
        external_id="occurrence",
        start_at=START,
        end_at=WINDOW.end,
    )
    session.add(event)
    await session.flush()
    repository = ImportedEventRepository(session)
    assert await repository.busy_intervals(owner.id, WINDOW) == (WINDOW,)

    event.is_cancelled = True
    await session.flush()
    assert await repository.busy_intervals(owner.id, WINDOW) == ()

    event.is_cancelled = False
    event.start_at = WINDOW.end
    event.end_at = WINDOW.end + timedelta(hours=1)
    await session.flush()
    assert await repository.busy_intervals(owner.id, WINDOW) == ()


@pytest.mark.parametrize("invalid", ["duplicate", "interval", "source", "external_id"])
async def test_event_storage_rejects_invalid_rows(session: AsyncSession, invalid: str) -> None:
    owner = await make_user(session)
    values = {
        "user_id": owner.id,
        "source_id": "calendar",
        "external_id": "occurrence",
        "start_at": START,
        "end_at": WINDOW.end,
    }
    session.add(ImportedEvent(**values))
    await session.flush()
    if invalid == "interval":
        values["end_at"] = START
        values["external_id"] = "invalid"
    elif invalid == "source":
        values["source_id"] = ""
    elif invalid == "external_id":
        values["external_id"] = ""

    with pytest.raises(IntegrityError):
        async with session.begin_nested():
            session.add(ImportedEvent(**values))
            await session.flush()


async def test_event_identity_is_scoped_to_owner_and_calendar_and_deleted_with_owner(
    session: AsyncSession,
) -> None:
    owner = await make_user(session)
    other = await make_user(session, f"{uuid4()}@example.ru")
    session.add_all(
        ImportedEvent(
            user_id=user_id,
            source_id=source_id,
            external_id="same-external-id",
            start_at=START,
            end_at=WINDOW.end,
        )
        for user_id, source_id in (
            (owner.id, "calendar-a"),
            (owner.id, "calendar-b"),
            (other.id, "calendar-a"),
        )
    )
    await session.flush()
    await session.execute(delete(User).where(User.id == owner.id))
    repository = ImportedEventRepository(session)
    assert await repository.busy_intervals(owner.id, WINDOW) == ()
    assert await repository.busy_intervals(other.id, WINDOW) == (WINDOW,)
