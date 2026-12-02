from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from pydantic import TypeAdapter, ValidationError
from starlette.datastructures import QueryParams

from app.modules.schedule.calendar_schemas import (
    CalendarDayDetails,
    CalendarDaySummary,
    CalendarInterval,
    CalendarOccupancy,
    CalendarPeriodQuery,
    CalendarPeriodResult,
)
from scripts.generate_calendar_contract import CONTRACT_PATH, content


def occupancy(**changes: object) -> dict[str, object]:
    return {"capacity_min": 480, "busy_min": 120, "free_min": 360, "load_factor": 0.25, **changes}


def missing_day(day: str = "2026-12-02") -> dict[str, object]:
    return {"date": day, "status": "missing", "schedule_ref": None, "occupancy": None}


def saved_day() -> dict[str, object]:
    return {
        "date": "2026-12-02",
        "status": "saved",
        "schedule_ref": {"id": str(UUID(int=1)), "version": 2, "timezone": "Asia/Yekaterinburg"},
        "occupancy": occupancy(),
    }


def period(**changes: object) -> dict[str, object]:
    return {
        "from_date": "2026-12-02",
        "to_date": "2026-12-03",
        "timezone": "Asia/Yekaterinburg",
        "detail": "summary",
        "days": [saved_day(), missing_day("2026-12-03")],
        "saved_days": 1,
        "missing_days": 1,
        "occupancy": occupancy(),
        **changes,
    }


@pytest.mark.parametrize("length", [1, 7, 28, 29, 30, 31, 42])
def test_query_accepts_calendar_ranges_including_full_month_grid(length: int) -> None:
    start = date(2026, 12, 2)
    query = CalendarPeriodQuery.model_validate(
        {"from": start.isoformat(), "to": (start + timedelta(days=length - 1)).isoformat()}
    )
    assert query.from_date == start
    assert query.detail == "summary"


@pytest.mark.parametrize(
    "payload",
    [
        {"from": "2026-12-02", "to": "2026-12-01"},
        {"from": "2026-12-02", "to": "2027-01-13"},
        {"from": "2026-12-02"},
        {"to": "2026-12-02"},
        {"from": "2026-12-02T00:00:00Z", "to": "2026-12-03"},
        {"from": 1796169600, "to": "2026-12-03"},
        {"from": "2026-12-02", "to": "2026-12-03", "detail": "week"},
        {"from": "2026-12-02", "to": "2026-12-03", "user_id": str(UUID(int=2))},
        QueryParams("from=2026-12-02&from=2026-12-03&to=2026-12-04"),
        QueryParams("from=2026-12-02&to=2026-12-04&detail=full&detail=summary"),
    ],
)
def test_query_rejects_invalid_or_ambiguous_ranges(payload: object) -> None:
    with pytest.raises(ValidationError):
        CalendarPeriodQuery.model_validate(payload)


def test_full_query_uses_existing_query_parameter_conventions() -> None:
    query = CalendarPeriodQuery.model_validate(
        QueryParams("from=2026-12-02&to=2026-12-02&detail=full")
    )
    assert query.detail == "full"
    assert query.model_dump(mode="json", by_alias=True) == {
        "from": "2026-12-02",
        "to": "2026-12-02",
        "detail": "full",
    }


def test_free_window_retains_actual_elapsed_time_during_dst_fold() -> None:
    window = CalendarInterval(
        start_at=datetime.fromisoformat("2026-10-25T02:30:00+02:00"),
        end_at=datetime.fromisoformat("2026-10-25T02:30:00+01:00"),
    )
    assert window.start_at == datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
    assert window.end_at - window.start_at == timedelta(hours=1)


@pytest.mark.parametrize(
    "start,end",
    [
        ("2026-12-02T09:00:00", "2026-12-02T10:00:00Z"),
        ("2026-12-02T09:00:00Z", "2026-12-02T09:00:00Z"),
        ("2026-12-02T10:00:00Z", "2026-12-02T09:00:00Z"),
    ],
)
def test_free_window_rejects_naive_or_nonpositive_intervals(start: str, end: str) -> None:
    with pytest.raises(ValidationError):
        CalendarInterval.model_validate({"start_at": start, "end_at": end})


@pytest.mark.parametrize(
    "changes",
    [
        {"busy_min": -1},
        {"capacity_min": True},
        {"free_min": "360"},
        {"free_min": 0},
        {"load_factor": None},
        {"load_factor": 0.5},
        {"load_factor": float("nan")},
        {"load_factor": float("inf")},
    ],
)
def test_occupancy_rejects_inconsistent_totals(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        CalendarOccupancy.model_validate(occupancy(**changes))


def test_saved_day_without_capacity_is_distinct_from_missing_day() -> None:
    saved = CalendarDaySummary.model_validate(
        {
            **saved_day(),
            "occupancy": occupancy(capacity_min=0, busy_min=0, free_min=0, load_factor=None),
        }
    )
    missing = CalendarDaySummary.model_validate(missing_day())
    assert saved.occupancy is not None
    assert saved.occupancy.free_min == 0
    assert missing.occupancy is None
    with pytest.raises(ValidationError):
        CalendarDaySummary.model_validate({**missing_day(), "occupancy": occupancy()})


def test_period_preserves_missing_days_and_only_totals_saved_days() -> None:
    result = TypeAdapter(CalendarPeriodResult).validate_python(period())
    assert result.saved_days == result.missing_days == 1
    assert result.occupancy is not None
    assert result.occupancy.busy_min == 120
    assert "schedule" not in result.model_dump(mode="json")["days"][0]


@pytest.mark.parametrize(
    "changes",
    [
        {"days": [saved_day()]},
        {"days": [missing_day("2026-12-03"), saved_day()]},
        {"days": [saved_day(), saved_day()]},
        {"saved_days": 2, "missing_days": 0},
        {"occupancy": None},
        {"occupancy": occupancy(capacity_min=960, busy_min=240, free_min=720)},
        {"timezone": "Not/AZone"},
    ],
)
def test_period_rejects_incomplete_or_misleading_results(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(CalendarPeriodResult).validate_python(period(**changes))


def test_full_period_with_no_saved_plans_has_no_totals_or_free_windows() -> None:
    day = {**missing_day(), "schedule": None, "free_windows": None}
    result = TypeAdapter(CalendarPeriodResult).validate_python(
        period(detail="full", to_date="2026-12-02", days=[day], saved_days=0, occupancy=None)
    )
    assert isinstance(result.days[0], CalendarDayDetails)
    assert result.occupancy is None
    with pytest.raises(ValidationError):
        CalendarDayDetails.model_validate({**day, "free_windows": []})


def test_full_day_reuses_saved_schedule_and_checks_identity_and_windows() -> None:
    payload: dict[str, Any] = {
        **saved_day(),
        "occupancy": occupancy(capacity_min=60, busy_min=0, free_min=60, load_factor=0),
        "schedule": {
            "id": str(UUID(int=1)),
            "planned_date": "2026-12-02",
            "timezone": "Asia/Yekaterinburg",
            "version": 2,
            "algorithm_version": "planner-1.1.0",
            "generated_at": "2026-12-02T00:00:00Z",
            "slots": [],
            "unscheduled": [],
            "metrics": {
                "requested_min": 0,
                "planned_min": 0,
                "capacity_min": 60,
                "high_intensity_min": 0,
                "critical_level": 0,
                "load_factor": 0,
                "moved_min": 0,
            },
            "warnings": [],
            "moves": [],
        },
        "free_windows": [{"start_at": "2026-12-02T08:00:00Z", "end_at": "2026-12-02T09:00:00Z"}],
    }
    assert CalendarDayDetails.model_validate(payload).schedule is not None
    for field, value in [("version", 3), ("planned_date", "2026-12-03"), ("timezone", "UTC")]:
        with pytest.raises(ValidationError):
            CalendarDayDetails.model_validate(
                {**payload, "schedule": {**payload["schedule"], field: value}}
            )
    with pytest.raises(ValidationError):
        CalendarDayDetails.model_validate({**payload, "free_windows": payload["free_windows"] * 2})


def test_calendar_contract_matches_current_schemas() -> None:
    assert CONTRACT_PATH.read_bytes() == content()
