from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.core.time import local_day_bounds, local_time_candidates, parse_timezone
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


def _boundary(day: date, clock: time, tz: ZoneInfo, *, end: bool = False) -> datetime:
    wall = datetime.combine(day, clock)
    candidates = local_time_candidates(wall, tz)
    if candidates:
        return candidates[-1] if end else candidates[0]
    shifted = (wall.replace(tzinfo=tz, fold=fold).astimezone(UTC) for fold in (0, 1))
    return min(at for at in shifted if at.astimezone(tz).replace(tzinfo=None) >= wall)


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
    schedule: ScheduleReadResult, profile: ProfileFields
) -> tuple[CalendarOccupancy, tuple[CalendarInterval, ...]]:
    day = schedule.planned_date
    if day.isoweekday() not in profile.work_days or profile.wake_time == profile.sleep_time:
        return _occupancy(0, 0), ()
    tz = parse_timezone(schedule.timezone)
    day_start, day_end = local_day_bounds(day, tz)
    work_start = max(day_start, _boundary(day, profile.work_start, tz))
    work_end = min(day_end, _boundary(day, profile.work_end, tz, end=True))
    if work_start >= work_end:
        return _occupancy(0, 0), ()
    blocks = [
        Interval(slot.start_at, slot.end_at) for slot in schedule.slots if slot.kind != "task"
    ]
    wake = _boundary(day, profile.wake_time, tz)
    sleep = _boundary(day, profile.sleep_time, tz, end=True)
    if profile.wake_time < profile.sleep_time:
        if day_start < wake:
            blocks.append(Interval(day_start, wake))
        if sleep < day_end:
            blocks.append(Interval(sleep, day_end))
    elif sleep < wake:
        blocks.append(Interval(sleep, wake))
    if profile.lunch_duration_min:
        lunch_days = (day - timedelta(days=1), day) if day > date.min else (day,)
        for lunch_day in lunch_days:
            lunch = _boundary(lunch_day, profile.lunch_start, tz)
            blocks.append(Interval(lunch, lunch + timedelta(minutes=profile.lunch_duration_min)))
    available = _subtract((Interval(work_start, work_end),), blocks)
    free = _subtract(
        available,
        (Interval(slot.start_at, slot.end_at) for slot in schedule.slots if slot.kind == "task"),
    )
    return _occupancy(_minutes(available), _minutes(free)), tuple(
        CalendarInterval(start_at=item.start, end_at=item.end) for item in free
    )


def calendar_period(
    query: CalendarPeriodQuery, days: tuple[SchedulePeriodReadDay, ...], profile: ProfileFields
) -> CalendarPeriodResult:
    summaries: list[CalendarDaySummary] = []
    details: list[CalendarDayDetails] = []
    capacity = free = saved = 0
    for day in days:
        schedule = day.schedule
        reference = None
        occupancy = None
        windows = None
        if schedule is not None:
            reference = CalendarScheduleReference(
                id=schedule.id, version=schedule.version, timezone=schedule.timezone
            )
            occupancy, windows = day_occupancy(schedule, profile)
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
                CalendarDayDetails(**summary.model_dump(), schedule=schedule, free_windows=windows)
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
