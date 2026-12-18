from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from app.core.time import LocalTimeError, local_day_bounds, parse_timezone
from app.modules.calendar_integrations.models import ImportedCalendarEvent
from app.modules.calendar_integrations.repository import CalendarRepository
from app.modules.imported_events.repository import ImportedEventRepository
from app.modules.planner.constraints import overlaps
from app.modules.planner.contracts import Interval
from app.modules.schedule.read_models import ExternalCalendarEvent, ScheduleReadResult


@dataclass(frozen=True, slots=True)
class DayEvent:
    event: ImportedCalendarEvent
    interval: Interval


def _day_windows(timezones: Mapping[date, str]) -> dict[date, Interval]:
    bounds = {}
    for day, timezone in timezones.items():
        try:
            bounds[day] = Interval(*local_day_bounds(day, parse_timezone(timezone)))
        except (LocalTimeError, OverflowError):
            continue
    return bounds


async def imported_busy_by_day(
    repository: ImportedEventRepository, user_id: UUID, timezones: Mapping[date, str]
) -> dict[date, tuple[Interval, ...]]:
    bounds = _day_windows(timezones)
    if not bounds:
        return {}
    intervals = await repository.busy_intervals(
        user_id,
        Interval(
            min(window.start for window in bounds.values()),
            max(window.end for window in bounds.values()),
        ),
    )
    return {
        day: tuple(
            Interval(max(item.start, window.start), min(item.end, window.end))
            for item in intervals
            if overlaps(item, window)
        )
        for day, window in bounds.items()
    }


async def external_events_by_day(
    repository: CalendarRepository, user_id: UUID, timezones: Mapping[date, str]
) -> dict[date, tuple[DayEvent, ...]]:
    bounds = _day_windows(timezones)
    if not bounds:
        return {}
    events = await repository.events_for_period(
        user_id,
        start_at=min(window.start for window in bounds.values()),
        end_at=max(window.end for window in bounds.values()),
        start_date=min(bounds),
        end_date=max(bounds) + timedelta(days=1),
    )
    result = {}
    for day, window in bounds.items():
        selected = []
        for event in events:
            if event.start_at is not None and event.end_at is not None:
                start, end = max(event.start_at, window.start), min(event.end_at, window.end)
                if start < end:
                    selected.append(DayEvent(event, Interval(start, end)))
            elif event.start_date is not None and event.end_date is not None:
                if event.start_date <= day < event.end_date:
                    selected.append(DayEvent(event, window))
        if selected:
            result[day] = tuple(selected)
    return result


def busy_intervals(events: Sequence[DayEvent]) -> tuple[Interval, ...]:
    return tuple(item.interval for item in events if item.event.is_busy)


def read_external_events(
    events: Sequence[DayEvent], schedule: ScheduleReadResult | None
) -> tuple[ExternalCalendarEvent, ...]:
    if not events:
        return ()
    tasks = (
        [
            (slot.task_id, Interval(slot.start_at, slot.end_at))
            for slot in schedule.slots
            if slot.task_id is not None
        ]
        if schedule is not None
        else []
    )
    return tuple(
        ExternalCalendarEvent(
            id=item.event.id,
            provider=item.event.connection.provider,
            calendar_id=item.event.calendar_id,
            title=item.event.title,
            is_busy=item.event.is_busy,
            start_at=item.event.start_at,
            end_at=item.event.end_at,
            start_date=item.event.start_date,
            end_date=item.event.end_date,
            conflicting_task_ids=tuple(
                task_id for task_id, interval in tasks if overlaps(item.interval, interval)
            )
            if item.event.is_busy
            else (),
        )
        for item in events
    )
