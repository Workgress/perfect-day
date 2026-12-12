from datetime import UTC, date, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

from app.modules.imported_events.repository import ImportedEventRepository
from app.modules.planner.contracts import Interval


async def test_busy_days_split_overnight_event_and_include_empty_days() -> None:
    owner = uuid4()
    # 23:00 to 01:00 in Asia/Yekaterinburg.
    overnight = Interval(
        datetime(2026, 12, 14, 18, tzinfo=UTC), datetime(2026, 12, 14, 20, tzinfo=UTC)
    )
    repository = ImportedEventRepository(AsyncMock())
    repository.busy_intervals = AsyncMock(return_value=(overnight,))
    days = (date(2026, 12, 16), date(2026, 12, 14), date(2026, 12, 15), date(2026, 12, 14))

    result = await repository.busy_by_day(owner, days, "Asia/Yekaterinburg")

    midnight = datetime(2026, 12, 14, 19, tzinfo=UTC)
    assert result == {
        date(2026, 12, 14): (Interval(overnight.start, midnight),),
        date(2026, 12, 15): (Interval(midnight, overnight.end),),
        date(2026, 12, 16): (),
    }
    repository.busy_intervals.assert_awaited_once_with(
        owner,
        Interval(datetime(2026, 12, 13, 19, tzinfo=UTC), datetime(2026, 12, 16, 19, tzinfo=UTC)),
    )


async def test_all_day_event_keeps_actual_dst_day_length() -> None:
    # New York's local day is 25 hours when daylight saving time ends.
    all_day = Interval(datetime(2026, 11, 1, 4, tzinfo=UTC), datetime(2026, 11, 2, 5, tzinfo=UTC))
    repository = ImportedEventRepository(AsyncMock())
    repository.busy_intervals = AsyncMock(return_value=(all_day,))

    result = await repository.busy_by_day(uuid4(), (date(2026, 11, 1),), "America/New_York")

    assert result == {date(2026, 11, 1): (all_day,)}


async def test_empty_days_do_not_query_storage() -> None:
    session = AsyncMock()
    repository = ImportedEventRepository(session)
    assert await repository.busy_by_day(uuid4(), (), "Asia/Yekaterinburg") == {}
    session.execute.assert_not_awaited()
