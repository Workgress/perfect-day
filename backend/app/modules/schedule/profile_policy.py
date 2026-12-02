from datetime import date, datetime

from app.core.errors import AppError
from app.core.time import local_day_bounds, parse_timezone, to_utc

SCHEDULE_PROFILE_FIELDS = frozenset(
    {
        "birth_at_utc",
        "chronotype",
        "timezone",
        "work_start",
        "work_end",
        "work_days",
        "sleep_time",
        "wake_time",
        "lunch_start",
        "lunch_duration_min",
        "short_break_duration_min",
        "long_break_duration_min",
        "short_break_after_min",
        "long_break_after_min",
        "intensity_gap_min",
    }
)


def profile_replan_days(
    timezone: str, now: datetime, saved: tuple[tuple[date, str | None], ...]
) -> tuple[date, ...]:
    instant = to_utc(now)
    today = instant.astimezone(parse_timezone(timezone)).date()
    days = {today}
    for day, saved_timezone in saved:
        try:
            if saved_timezone is None:
                raise ValueError("Missing saved timezone")
            _, end = local_day_bounds(day, parse_timezone(saved_timezone))
        except (ValueError, OverflowError) as exc:
            raise AppError(
                409, "SCHEDULE_RESULT_INCOMPLETE", "Часовой пояс сохранённого плана некорректен"
            ) from exc
        if end > instant:
            days.add(day)
        elif day >= today:
            raise AppError(
                409,
                "PROFILE_SCHEDULE_CONFLICT",
                "Новый часовой пояс совпадает с датой завершённого плана",
                {
                    "reason_code": "CLOSED_DAY_IN_NEW_TIMEZONE",
                    "planned_date": day.isoformat(),
                    "schedule_timezone": saved_timezone,
                    "timezone": timezone,
                    "task_id": None,
                },
            )
    return tuple(sorted(days))
