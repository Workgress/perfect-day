from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

from app.modules.calendar_integrations.models import CalendarConnection, ImportedCalendarEvent
from app.modules.calendar_integrations.repository import CalendarRepository
from app.modules.imported_events.repository import ImportedEventRepository
from app.modules.planner.contracts import Interval
from app.modules.schedule.external import (
    busy_intervals,
    external_events_by_day,
    imported_busy_by_day,
    read_external_events,
)

DAY = date(2026, 12, 21)
NEXT = DAY + timedelta(days=1)


async def test_external_events_are_clipped_to_local_days_and_keep_original_dates() -> None:
    repository = AsyncMock(spec=CalendarRepository)
    connection = CalendarConnection(provider="google")
    start = datetime(2026, 12, 21, 18, 30, tzinfo=UTC)
    end = start + timedelta(hours=1)
    midnight = start + timedelta(minutes=30)
    day_start = datetime(2026, 12, 20, 19, tzinfo=UTC)
    day_end = datetime(2026, 12, 22, 19, tzinfo=UTC)
    timed = ImportedCalendarEvent(
        id=uuid4(),
        connection=connection,
        calendar_id="calendar",
        title="Evening meeting",
        is_busy=True,
        start_at=start,
        end_at=end,
    )
    all_day = ImportedCalendarEvent(
        id=uuid4(),
        connection=connection,
        calendar_id="calendar",
        title="Holiday",
        is_busy=False,
        start_date=NEXT,
        end_date=NEXT + timedelta(days=1),
    )
    repository.events_for_period.return_value = [timed, all_day]
    days = await external_events_by_day(
        repository, uuid4(), {DAY: "Asia/Yekaterinburg", NEXT: "Asia/Yekaterinburg"}
    )
    assert busy_intervals(days[DAY]) == (Interval(start, midnight),)
    assert busy_intervals(days[NEXT]) == (Interval(midnight, end),)
    assert len(days[DAY]) == 1
    first, second = read_external_events(days[DAY], None), read_external_events(days[NEXT], None)
    assert first[0] == second[0]
    assert (first[0].start_at, first[0].end_at) == (start, end)
    assert (second[1].start_date, second[1].end_date) == (NEXT, NEXT + timedelta(days=1))
    assert days[NEXT][1].interval == Interval(midnight, day_end)
    assert not second[1].is_busy and second[1].conflicting_task_ids == ()
    assert repository.events_for_period.await_args.kwargs == {
        "start_at": day_start,
        "end_at": day_end,
        "start_date": DAY,
        "end_date": NEXT + timedelta(days=1),
    }


async def test_external_events_skip_unrepresentable_local_dates() -> None:
    repository = AsyncMock(spec=CalendarRepository)
    assert (
        await external_events_by_day(
            repository, uuid4(), {date(2011, 12, 30): "Pacific/Apia", date.max: "UTC"}
        )
        == {}
    )
    repository.events_for_period.assert_not_awaited()


async def test_imported_busy_respects_each_saved_schedule_timezone() -> None:
    repository = AsyncMock(spec=ImportedEventRepository)
    owner = uuid4()
    start = datetime(2026, 12, 21, 19, 30, tzinfo=UTC)
    end = datetime(2026, 12, 22, 0, 30, tzinfo=UTC)
    repository.busy_intervals.return_value = (Interval(start, end),)
    days = await imported_busy_by_day(repository, owner, {DAY: "UTC", NEXT: "Asia/Yekaterinburg"})
    repository.busy_intervals.assert_awaited_once_with(
        owner,
        Interval(
            datetime(2026, 12, 21, 0, tzinfo=UTC),
            datetime(2026, 12, 22, 19, tzinfo=UTC),
        ),
    )
    assert days == {
        DAY: (Interval(start, datetime(2026, 12, 22, 0, tzinfo=UTC)),),
        NEXT: (Interval(start, end),),
    }
