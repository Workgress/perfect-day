from collections.abc import Iterable, Mapping
from datetime import date, timedelta

from app.modules.planner.availability import regime_lunch_intervals, regime_work_intervals
from app.modules.planner.contracts import Interval
from app.modules.schedule.calendar_schemas import (
    CalendarDayDetails,
    CalendarDaySummary,
    CalendarInterval,
    CalendarOccupancy,
    CalendarPeriodDetails,
    CalendarPeriodQuery,
    CalendarPeriodResult,
    CalendarPeriodSummary,
    CalendarScheduleReference,
)
from app.modules.schedule.external import DayEvent, busy_intervals, read_external_events
from app.modules.schedule.read_models import SchedulePeriodReadDay, ScheduleReadResult
from app.modules.users.schemas import ProfileFields


def _merge(intervals: Iterable[Interval]) -> tuple[Interval, ...]:
    result: list[Interval] = []
    for interval in sorted(intervals, key=lambda value: value.start):
        if result and interval.start <= result[-1].end:
            previous = result.pop()
            result.append(Interval(previous.start, max(previous.end, interval.end)))
        else:
            result.append(interval)
    return tuple(result)


def _subtract(base: tuple[Interval, ...], blocks: Iterable[Interval]) -> tuple[Interval, ...]:
    merged = _merge(blocks)
    result = []
    for interval in base:
        cursor = interval.start
        for block in merged:
            if block.end <= cursor:
                continue
            if block.start >= interval.end:
                break
            if block.start > cursor:
                result.append(Interval(cursor, block.start))
            cursor = min(interval.end, max(cursor, block.end))
            if cursor == interval.end:
                break
        if cursor < interval.end:
            result.append(Interval(cursor, interval.end))
    return _merge(result)


def _minutes(intervals: Iterable[Interval]) -> int:
    return sum((item.end - item.start for item in intervals), timedelta()) // timedelta(minutes=1)


def _occupancy(capacity: int, free: int) -> CalendarOccupancy:
    busy = capacity - free
    return CalendarOccupancy(
        capacity_min=capacity,
        busy_min=busy,
        free_min=free,
        load_factor=busy / capacity if capacity else None,
    )


def day_occupancy(
    schedule: ScheduleReadResult, profile: ProfileFields, external_busy: tuple[Interval, ...] = ()
) -> tuple[CalendarOccupancy, tuple[CalendarInterval, ...]]:
    day = schedule.planned_date
    work = regime_work_intervals(day, profile, timezone=schedule.timezone)
    blocks = [
        Interval(slot.start_at, slot.end_at) for slot in schedule.slots if slot.kind != "task"
    ]
    blocks.extend(regime_lunch_intervals(day, profile, timezone=schedule.timezone))
    available = _subtract(work, blocks)
    free = _subtract(
        available,
        (
            *external_busy,
            *(
                Interval(slot.start_at, slot.end_at)
                for slot in schedule.slots
                if slot.kind == "task"
            ),
        ),
    )
    return _occupancy(_minutes(available), _minutes(free)), tuple(
        CalendarInterval(start_at=item.start, end_at=item.end) for item in free
    )


def calendar_period(
    query: CalendarPeriodQuery,
    days: tuple[SchedulePeriodReadDay, ...],
    profile: ProfileFields,
    external_events: Mapping[date, tuple[DayEvent, ...]] | None = None,
    imported_busy: Mapping[date, tuple[Interval, ...]] | None = None,
) -> CalendarPeriodResult:
    summaries: list[CalendarDaySummary] = []
    details: list[CalendarDayDetails] = []
    capacity = free = saved = 0
    for day in days:
        events = external_events.get(day.date, ()) if external_events is not None else ()
        schedule = day.schedule
        reference = None
        occupancy = None
        windows = None
        if schedule is not None:
            reference = CalendarScheduleReference(
                id=schedule.id, version=schedule.version, timezone=schedule.timezone
            )
            legacy = imported_busy.get(day.date, ()) if imported_busy is not None else ()
            occupancy, windows = day_occupancy(
                schedule, profile, (*busy_intervals(events), *legacy)
            )
            capacity += occupancy.capacity_min
            free += occupancy.free_min
            saved += 1
        summary = CalendarDaySummary(
            date=day.date,
            status="saved" if schedule is not None else "missing",
            schedule_ref=reference,
            occupancy=occupancy,
        )
        if query.detail == "full":
            details.append(
                CalendarDayDetails(
                    **summary.model_dump(),
                    schedule=schedule,
                    free_windows=windows,
                    external_events=read_external_events(events, schedule),
                )
            )
        else:
            summaries.append(summary)
    totals = _occupancy(capacity, free) if saved else None
    if query.detail == "full":
        return CalendarPeriodDetails(
            detail="full",
            from_date=query.from_date,
            to_date=query.to_date,
            timezone=profile.timezone,
            days=tuple(details),
            saved_days=saved,
            missing_days=len(days) - saved,
            occupancy=totals,
        )
    return CalendarPeriodSummary(
        detail="summary",
        from_date=query.from_date,
        to_date=query.to_date,
        timezone=profile.timezone,
        days=tuple(summaries),
        saved_days=saved,
        missing_days=len(days) - saved,
        occupancy=totals,
    )
