from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

from app.core.time import LocalTimeError, local_day_bounds, local_time_candidates, parse_timezone
from app.modules.planner.contracts import Interval


def subtract_intervals(
    windows: tuple[Interval, ...], occupied: tuple[Interval, ...]
) -> tuple[Interval, ...]:
    if not occupied:
        return windows
    result = []
    ordered = sorted(occupied, key=lambda item: item.start)
    for window in windows:
        cursor = window.start
        for item in ordered:
            start, end = max(window.start, item.start), min(window.end, item.end)
            if start >= end or end <= cursor:
                continue
            if cursor < start:
                result.append(Interval(cursor, start))
            cursor = max(cursor, end)
        if cursor < window.end:
            result.append(Interval(cursor, window.end))
    return tuple(result)


class Regime(Protocol):
    @property
    def timezone(self) -> str: ...

    @property
    def work_start(self) -> time: ...

    @property
    def work_end(self) -> time: ...

    @property
    def wake_time(self) -> time: ...

    @property
    def sleep_time(self) -> time: ...

    @property
    def work_days(self) -> Sequence[int]: ...

    @property
    def lunch_start(self) -> time: ...

    @property
    def lunch_duration_min(self) -> int: ...


def local_boundary(day: date, clock: time, tz: ZoneInfo, *, end: bool = False) -> datetime:
    wall = datetime.combine(day, clock)
    candidates = local_time_candidates(wall, tz)
    if candidates:
        return candidates[-1] if end else candidates[0]
    shifted = (wall.replace(tzinfo=tz, fold=fold).astimezone(UTC) for fold in (0, 1))
    return min(at for at in shifted if at.astimezone(tz).replace(tzinfo=None) >= wall)


def regime_work_intervals(
    day: date, profile: Regime, *, timezone: str | None = None
) -> tuple[Interval, ...]:
    tz = parse_timezone(timezone if timezone is not None else profile.timezone)
    day_start, day_end = local_day_bounds(day, tz)
    start = max(day_start, local_boundary(day, profile.work_start, tz))
    end = min(day_end, local_boundary(day, profile.work_end, tz, end=True))
    if start >= end:
        raise LocalTimeError("WORK_WINDOW_INVALID", "Рабочее окно отсутствует на выбранной дате")
    if day.isoweekday() not in profile.work_days or profile.wake_time == profile.sleep_time:
        return ()
    wake = local_boundary(day, profile.wake_time, tz)
    sleep = local_boundary(day, profile.sleep_time, tz, end=True)
    awake = (
        ((wake, sleep),)
        if profile.wake_time < profile.sleep_time
        else ((day_start, sleep), (wake, day_end))
    )
    intervals = tuple(
        Interval(max(start, left), min(end, right))
        for left, right in awake
        if max(start, left) < min(end, right)
    )
    result: list[Interval] = []
    for interval in intervals:
        if result and interval.start <= result[-1].end:
            previous = result.pop()
            result.append(Interval(previous.start, max(previous.end, interval.end)))
        else:
            result.append(interval)
    return tuple(result)


def regime_lunch_intervals(
    day: date, profile: Regime, *, timezone: str | None = None
) -> tuple[Interval, ...]:
    if not profile.lunch_duration_min:
        return ()
    tz = parse_timezone(timezone if timezone is not None else profile.timezone)
    day_start, day_end = local_day_bounds(day, tz)
    result = []
    lunch_days = (day - timedelta(days=1), day) if day > date.min else (day,)
    for lunch_day in lunch_days:
        if lunch_day != day:
            try:
                local_day_bounds(lunch_day, tz)
            except LocalTimeError:
                continue
        lunch = local_boundary(lunch_day, profile.lunch_start, tz)
        start = max(day_start, lunch)
        end = min(day_end, lunch + timedelta(minutes=profile.lunch_duration_min))
        if start < end:
            result.append(Interval(start, end))
    return tuple(result)
