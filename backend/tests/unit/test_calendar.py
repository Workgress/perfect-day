from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modules.schedule.calendar import calendar_period, day_occupancy
from app.modules.schedule.calendar_schemas import CalendarPeriodQuery
from app.modules.schedule.read_models import SchedulePeriodReadDay, ScheduleReadResult
from app.modules.users.schemas import ProfileFields


def schedule(
    slots: tuple[tuple[str, str, str], ...] = (),
    day: str = "2026-12-02",
    timezone: str = "UTC",
) -> ScheduleReadResult:
    return ScheduleReadResult.model_validate(
        {
            "id": UUID(int=1),
            "planned_date": day,
            "timezone": timezone,
            "version": 1,
            "algorithm_version": "planner-1.1.0",
            "generated_at": "2026-12-02T00:00:00Z",
            "slots": [
                {
                    "id": UUID(int=index),
                    "kind": kind,
                    "task_id": UUID(int=index) if kind == "task" else None,
                    "start_at": start,
                    "end_at": end,
                    "is_pinned": False,
                    "reason_codes": [],
                    "explanation": None,
                }
                for index, (kind, start, end) in enumerate(slots, 1)
            ],
            "unscheduled": [],
            "warnings": [],
            "moves": [],
            "metrics": {
                "requested_min": 0,
                "planned_min": 0,
                "capacity_min": 0,
                "high_intensity_min": 0,
                "critical_level": 0,
                "load_factor": 1,
                "moved_min": 0,
            },
        }
    )


def test_overlapping_tasks_and_system_slots_are_counted_once() -> None:
    plan = schedule(
        (
            ("task", "2026-12-02T08:00:00Z", "2026-12-02T10:00:00Z"),
            ("task", "2026-12-02T09:00:00Z", "2026-12-02T11:00:00Z"),
            ("lunch", "2026-12-02T10:30:00Z", "2026-12-02T11:30:00Z"),
            ("rest", "2026-12-02T11:00:00Z", "2026-12-02T12:00:00Z"),
            ("break", "2026-12-02T11:30:00Z", "2026-12-02T12:30:00Z"),
        )
    )
    metrics, windows = day_occupancy(plan, ProfileFields())
    assert (metrics.capacity_min, metrics.busy_min, metrics.free_min) == (450, 150, 300)
    assert len(windows) == 1
    assert windows[0].model_dump(mode="json") == {
        "start_at": "2026-12-02T13:00:00Z",
        "end_at": "2026-12-02T18:00:00Z",
    }


def test_tasks_are_clipped_to_work_window_and_touching_tasks_leave_no_gap() -> None:
    plan = schedule(
        (
            ("task", "2026-12-02T07:00:00Z", "2026-12-02T09:00:00Z"),
            ("task", "2026-12-02T09:00:00Z", "2026-12-02T10:00:00Z"),
            ("task", "2026-12-02T17:00:00Z", "2026-12-02T19:00:00Z"),
        )
    )
    metrics, windows = day_occupancy(plan, ProfileFields(lunch_duration_min=0))
    assert (metrics.capacity_min, metrics.busy_min, metrics.free_min) == (600, 180, 420)
    assert len(windows) == 1
    assert windows[0].start_at.hour == 10 and windows[0].end_at.hour == 17


def test_sleep_limits_availability_and_calendar_does_not_depend_on_now() -> None:
    metrics, windows = day_occupancy(
        schedule(), ProfileFields(wake_time=time(9), sleep_time=time(17))
    )
    assert metrics.capacity_min == metrics.free_min == 420
    assert [(item.start_at.hour, item.end_at.hour) for item in windows] == [(9, 12), (13, 17)]


def test_sleep_during_day_allows_two_awake_intervals() -> None:
    metrics, windows = day_occupancy(
        schedule(),
        ProfileFields(
            work_start=time(0),
            work_end=time(23),
            wake_time=time(22),
            sleep_time=time(6),
            lunch_duration_min=0,
        ),
    )
    assert metrics.capacity_min == metrics.free_min == 420
    assert [(item.start_at.hour, item.end_at.hour) for item in windows] == [(0, 6), (22, 23)]


@pytest.mark.parametrize(
    "profile", [ProfileFields(work_days=[]), ProfileFields(wake_time=time(23))]
)
def test_day_without_available_work_has_zero_capacity(profile: ProfileFields) -> None:
    metrics, windows = day_occupancy(schedule(), profile)
    assert metrics.capacity_min == metrics.busy_min == metrics.free_min == 0
    assert metrics.load_factor is None and windows == ()


@pytest.mark.parametrize("day,expected", [("2026-10-25", 240), ("2026-03-29", 120)])
def test_dst_uses_actual_elapsed_minutes_in_saved_timezone(day: str, expected: int) -> None:
    metrics, _ = day_occupancy(
        schedule(day=day, timezone="Europe/Berlin"),
        ProfileFields(
            timezone="Asia/Yekaterinburg",
            work_start=time(1),
            work_end=time(4),
            wake_time=time(0),
            work_days=[7],
            lunch_duration_min=0,
        ),
    )
    assert metrics.free_min == expected


@pytest.mark.parametrize("day,expected", [("2026-10-25", 150), ("2026-03-29", 30)])
def test_ambiguous_and_nonexistent_work_start_has_defined_behavior(day: str, expected: int) -> None:
    metrics, _ = day_occupancy(
        schedule(day=day, timezone="Europe/Berlin"),
        ProfileFields(
            work_start=time(2, 30),
            work_end=time(4),
            wake_time=time(0),
            work_days=[7],
            lunch_duration_min=0,
        ),
    )
    assert metrics.free_min == expected


def test_fractional_minutes_keep_exact_windows_and_do_not_overstate_free_minutes() -> None:
    plan = schedule((("task", "2026-12-02T08:00:00Z", "2026-12-02T08:00:30Z"),))
    metrics, windows = day_occupancy(plan, ProfileFields(work_end=time(9), lunch_duration_min=0))
    assert (metrics.capacity_min, metrics.busy_min, metrics.free_min) == (60, 1, 59)
    assert windows[0].start_at.second == 30


def test_previous_days_lunch_crossing_midnight_blocks_start_of_day() -> None:
    metrics, windows = day_occupancy(
        schedule(),
        ProfileFields(
            work_start=time(0),
            work_end=time(3),
            wake_time=time(0),
            sleep_time=time(23),
            lunch_start=time(23, 30),
            lunch_duration_min=120,
        ),
    )
    assert metrics.free_min == 90
    assert windows[0].start_at.hour == 1 and windows[0].start_at.minute == 30


@given(
    st.lists(
        st.tuples(
            st.sampled_from(["task", "break", "lunch", "rest"]),
            st.integers(0, 90),
            st.integers(0, 90),
        ),
        max_size=20,
    )
)
def test_random_overlaps_match_discrete_minute_occupancy(
    data: list[tuple[str, int, int]],
) -> None:
    origin = datetime(2026, 12, 2, 7, 45, tzinfo=UTC)
    intervals = [(kind, min(a, b), max(a, b)) for kind, a, b in data if a != b]
    plan = schedule(
        tuple(
            (
                kind,
                (origin + timedelta(minutes=a)).isoformat(),
                (origin + timedelta(minutes=b)).isoformat(),
            )
            for kind, a, b in intervals
        )
    )
    available = set(range(15, 75))
    occupied: set[int] = set()
    for kind, a, b in intervals:
        if kind == "task":
            occupied.update(range(a, b))
        else:
            available.difference_update(range(a, b))
    expected_free = available - occupied
    metrics, windows = day_occupancy(plan, ProfileFields(work_end=time(9), lunch_duration_min=0))
    assert metrics.capacity_min == len(available)
    assert metrics.free_min == len(expected_free)
    assert metrics.busy_min == len(available & occupied)
    actual_free = {
        minute
        for window in windows
        for minute in range(
            int((window.start_at - origin).total_seconds() // 60),
            int((window.end_at - origin).total_seconds() // 60),
        )
    }
    assert actual_free == expected_free


@pytest.mark.parametrize("detail", ["summary", "full"])
def test_period_uses_weighted_load_and_keeps_missing_day_unknown(detail: str) -> None:
    first = schedule(
        (
            ("task", "2026-12-02T08:00:00Z", "2026-12-02T09:00:00Z"),
            ("rest", "2026-12-02T09:00:00Z", "2026-12-02T12:00:00Z"),
        )
    )
    second = schedule((("rest", "2026-12-03T08:00:00Z", "2026-12-03T09:00:00Z"),), day="2026-12-03")
    query = CalendarPeriodQuery.model_validate(
        {"from": "2026-12-02", "to": "2026-12-04", "detail": detail}
    )
    result = calendar_period(
        query,
        (
            SchedulePeriodReadDay(date=first.planned_date, schedule=first, tasks=()),
            SchedulePeriodReadDay(date=second.planned_date, schedule=second, tasks=()),
            SchedulePeriodReadDay(date=date(2026, 12, 4), schedule=None, tasks=()),
        ),
        ProfileFields(work_end=time(12), lunch_duration_min=0),
    )
    assert result.saved_days == 2 and result.missing_days == 1
    assert result.occupancy is not None
    assert result.occupancy.load_factor == 0.25
    assert result.occupancy.free_min == 180
    assert result.days[-1].occupancy is None
    payload = result.model_dump(mode="json")
    assert ("free_windows" in payload["days"][0]) == (detail == "full")
