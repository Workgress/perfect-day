from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta

import pytest

from app.modules.planner.constraints import (
    ConstraintError,
    check_placement,
    prepare_day,
    required_break_minutes,
)
from app.modules.planner.contracts import Interval, PlanContext, PlanProfile, PlanSlot
from app.modules.planner.engine import build_schedule
from app.modules.planner.replan import replan_remaining_day
from app.modules.schedule.adapters import profile_snapshot
from app.modules.schedule.calendar import day_occupancy
from app.modules.schedule.placement import selected_placement_refusals
from app.modules.users.schemas import ProfileFields, ProfileState
from tests.unit.test_calendar import schedule
from tests.unit.test_planner_schedule import DAY, at, context, task


def test_snapshot_carries_all_saved_regime_fields() -> None:
    state = ProfileState.model_validate(
        {
            "birth_at_utc": "2000-01-01T12:00:00Z",
            "chronotype": "owl",
            "chronotype_source": "manual",
            "onboarding_completed_at": None,
            "updated_at": "2026-12-02T00:00:00Z",
            "timezone": "Europe/Berlin",
            "wake_time": "06:30:00",
            "work_days": [1, 3, 5],
            "lunch_start": "13:30:00",
            "lunch_duration_min": 45,
            "short_break_duration_min": 10,
            "long_break_duration_min": 20,
            "short_break_after_min": 60,
            "long_break_after_min": 90,
            "intensity_gap_min": 5,
        }
    )
    result = profile_snapshot(state)
    assert result.timezone == "Europe/Berlin" and result.chronotype == "owl"
    assert result.work_days == (1, 3, 5)
    for field in (
        "wake_time",
        "sleep_time",
        "work_start",
        "work_end",
        "lunch_start",
        "lunch_duration_min",
        "short_break_duration_min",
        "long_break_duration_min",
        "short_break_after_min",
        "long_break_after_min",
        "intensity_gap_min",
    ):
        assert getattr(result, field) == getattr(state, field)


def test_custom_short_break_is_used_for_check_generation_and_replan() -> None:
    first = task(0, 60, is_pinned=True, pinned_start=at(8))
    second = task(1, 15, preferred_start=time(9, 15))
    ctx = context(first, second)
    ctx = replace(
        ctx,
        profile=replace(
            ctx.profile,
            short_break_duration_min=20,
            short_break_after_min=45,
            long_break_after_min=90,
        ),
    )
    prepared = prepare_day(ctx)
    rejected = Interval(at(9, 15), at(9, 30))
    assert "INSUFFICIENT_BREAK" in check_placement(prepared, second, rejected).reasons
    assert check_placement(prepared, second, Interval(at(9, 30), at(9, 45))).allowed
    refusals = selected_placement_refusals(ctx, second, rejected, ())
    assert any(item.code == "INSUFFICIENT_BREAK" for item in refusals)
    generated = build_schedule(ctx)
    second_slot = next(slot for slot in generated.slots if slot.task == second.ref)
    assert second_slot.interval.start >= at(9, 20)
    assert any(
        slot.kind == "break" and slot.interval.end - slot.interval.start == timedelta(minutes=20)
        for slot in generated.slots
    )
    result = replan_remaining_day(ctx, generated.slots)
    assert next(slot for slot in result.plan.slots if slot.task == first.ref).interval.start == at(
        8
    )
    assert next(slot for slot in result.plan.slots if slot.task == second.ref).interval.start >= at(
        9, 20
    )


def test_custom_long_break_is_enforced_between_routine_tasks() -> None:
    first = task(0, 130, is_pinned=True, pinned_start=at(8))
    second = task(1, 15)
    ctx = context(first, second)
    ctx = replace(ctx, profile=replace(ctx.profile, long_break_duration_min=50))
    prepared = prepare_day(ctx)
    assert not check_placement(prepared, second, Interval(at(10, 30), at(10, 45))).allowed
    assert check_placement(prepared, second, Interval(at(11), at(11, 15))).allowed


def test_largest_applicable_break_wins_even_if_intensity_gap_is_longer() -> None:
    first, second = task(0, 60, "intellectual"), task(1, 15, "intellectual")
    profile = replace(
        context().profile,
        intensity_gap_min=60,
        short_break_duration_min=10,
        long_break_duration_min=20,
        short_break_after_min=45,
        long_break_after_min=90,
    )
    assert required_break_minutes(first, second, 60, profile=profile) == 60


def test_custom_short_rest_resets_continuous_work_counter() -> None:
    first = task(0, 60, is_pinned=True, pinned_start=at(8))
    middle = task(1, 30, is_pinned=True, pinned_start=at(9, 5))
    last = task(2, 15)
    ctx = context(first, middle, last)
    ctx = replace(
        ctx,
        profile=replace(
            ctx.profile,
            short_break_duration_min=5,
            short_break_after_min=75,
        ),
    )
    assert check_placement(prepare_day(ctx), last, Interval(at(9, 35), at(9, 50))).allowed


def test_sleep_limits_candidates_and_manual_placement() -> None:
    item = task(0, 60)
    ctx = context(item)
    ctx = replace(ctx, profile=replace(ctx.profile, wake_time=time(9), sleep_time=time(17)))
    prepared = prepare_day(ctx)
    assert prepared.capacity_min == 420
    assert "OUTSIDE_WORK_WINDOW" in check_placement(prepared, item, Interval(at(8), at(9))).reasons
    generated = build_schedule(ctx)
    for slot in generated.slots:
        assert at(9) <= slot.interval.start < slot.interval.end <= at(17)


def test_nonworking_day_has_no_new_task_placements() -> None:
    item = task(0, 30)
    ctx = context(item)
    ctx = replace(ctx, profile=replace(ctx.profile, work_days=(1, 2, 3, 4, 5)))
    assert DAY.isoweekday() == 6
    generated = build_schedule(ctx)
    assert generated.metrics.capacity_min == 0
    assert not any(slot.task is not None for slot in generated.slots)
    assert generated.unscheduled[0].task == item.ref


def test_future_pin_during_sleep_is_rejected_without_changing_history() -> None:
    item = task(0, 30, is_pinned=True, pinned_start=at(8))
    ctx = context(item)
    ctx = replace(ctx, profile=replace(ctx.profile, wake_time=time(9)))
    with pytest.raises(ConstraintError) as error:
        build_schedule(ctx)
    assert error.value.code == "OUTSIDE_WORK_WINDOW"


def test_replan_keeps_previous_days_lunch_and_reserves_todays_late_lunch() -> None:
    item = task(0, 15, preferred_start=time(23, 30))
    ctx = context(item)
    ctx = replace(
        ctx,
        now=at(2),
        profile=replace(
            ctx.profile,
            work_start=time.min,
            work_end=time(23, 59),
            wake_time=time(22),
            sleep_time=time(6),
            lunch_start=time(23, 30),
            lunch_duration_min=120,
        ),
    )
    taken = PlanSlot("lunch", Interval(at(0), at(1, 30)), preservation="system")
    result = replan_remaining_day(ctx, (taken,))
    lunches = [slot for slot in result.plan.slots if slot.kind == "lunch"]
    assert len(lunches) == 2
    assert lunches[0] == taken
    assert lunches[1].interval == Interval(at(23, 30), at(23, 59))
    placed = next(slot for slot in result.plan.slots if slot.task == item.ref)
    assert placed.interval.end <= at(23, 30)


@pytest.mark.parametrize(
    "day,zone,wake,sleep,work_days",
    [
        (date(2026, 12, 2), "UTC", time(1), time(3), (1, 2, 3, 4, 5)),
        (date(2026, 12, 2), "UTC", time(3), time(1), (1, 2, 3, 4, 5)),
        (date(2026, 3, 29), "Europe/Berlin", time.min, time(23), (7,)),
        (date(2026, 10, 25), "Europe/Berlin", time.min, time(23), (7,)),
        (date(2026, 10, 25), "Europe/Berlin", time(2, 45), time(2, 15), (7,)),
        (date(2026, 12, 2), "Asia/Yekaterinburg", time(7), time(23), ()),
    ],
)
def test_calendar_and_planner_share_availability_and_lunch(
    day: date,
    zone: str,
    wake: time,
    sleep: time,
    work_days: tuple[int, ...],
) -> None:
    profile = PlanProfile(
        datetime(2000, 1, 1, tzinfo=UTC),
        zone,
        "dove",
        time.min,
        time(4),
        sleep,
        wake_time=wake,
        work_days=work_days,
        lunch_start=time(2, 30),
        lunch_duration_min=60,
    )
    ctx = PlanContext(profile, day, datetime(1999, 1, 1, tzinfo=UTC), (), "initial")
    prepared = prepare_day(ctx)
    settings = ProfileFields(
        timezone=zone,
        work_start=time.min,
        work_end=time(4),
        wake_time=wake,
        sleep_time=sleep,
        work_days=list(work_days),
        lunch_start=time(2, 30),
        lunch_duration_min=60,
    )
    metrics, windows = day_occupancy(schedule(day=day.isoformat(), timezone=zone), settings)
    assert prepared.capacity_min == metrics.capacity_min == metrics.free_min
    assert sum((window.end_at - window.start_at for window in windows), timedelta()) == timedelta(
        minutes=prepared.capacity_min
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("short_break_duration_min", 0),
        ("short_break_duration_min", True),
        ("long_break_duration_min", 10),
        ("long_break_after_min", 60),
        ("intensity_gap_min", 61),
        ("wake_time", time(23)),
    ],
)
def test_internal_snapshots_reject_invalid_settings(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        replace(context().profile, **{field: value})
