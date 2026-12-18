from copy import deepcopy
from dataclasses import replace
from datetime import timedelta

import pytest

from app.modules.planner.constraints import (
    ConstraintError,
    check_placement,
    feasible_intervals,
    overlaps,
    prepare_day,
    summarize_day,
)
from app.modules.planner.contracts import Interval, PlanSlot
from app.modules.planner.engine import build_schedule
from app.modules.planner.replan import replan_remaining_day
from tests.unit.test_planner_policy import DAY, at, context, future, task


def test_external_busy_rejects_overlap_but_allows_touching_endpoints() -> None:
    item = task(kind="routine", duration=30)
    busy = Interval(at(9), at(10))
    prepared = prepare_day(context(item, busy_intervals=(busy,)))
    assert check_placement(prepared, item, Interval(at(8, 30), at(9))).allowed
    assert check_placement(prepared, item, Interval(at(10), at(10, 30))).allowed
    assert check_placement(prepared, item, Interval(at(9), at(9, 30))).reasons == (
        "EXTERNAL_INTERVAL_OCCUPIED",
    )
    assert all(not overlaps(span, busy) for span in feasible_intervals(prepared, item))


def test_busy_union_and_lunch_reduce_capacity_once_even_outside_work() -> None:
    ctx = context(
        busy_intervals=(
            Interval(at(10), at(13)),
            Interval(at(9), at(11)),
            Interval(at(0), at(7)),
        )
    )
    prepared = prepare_day(ctx, load_factor=0.8)
    assert prepared.capacity_min == summarize_day(prepared).capacity_min == 288
    assert [slot.kind for slot in prepared.slots] == ["lunch"]


def test_only_remaining_free_window_is_used_and_input_is_immutable() -> None:
    busy = (Interval(at(8), at(10)), Interval(at(11), at(18)))
    ctx = context(task(kind="routine"), busy_intervals=busy)
    before = deepcopy(ctx)
    result = build_schedule(ctx)
    work = [slot for slot in result.slots if slot.task is not None]
    assert len(work) == 1 and work[0].interval == Interval(at(10), at(11))
    assert not result.unscheduled and result.metrics.capacity_min == 60
    assert ctx == before and build_schedule(ctx) == result


def test_all_day_busy_leaves_task_unplaced_with_reason() -> None:
    ctx = context(
        task(kind="routine"),
        allow_date_change=False,
        busy_intervals=(Interval(at(0), at(0) + timedelta(days=1)),),
    )
    result = build_schedule(ctx)
    assert result.metrics.capacity_min == result.metrics.planned_min == 0
    assert "EXTERNAL_INTERVAL_OCCUPIED" in result.unscheduled[0].reason_codes
    assert "импортированными событиями" in result.unscheduled[0].explanation


def test_critical_rest_avoids_external_events_and_reports_full_day_shortfall() -> None:
    busy = Interval(at(8), at(17))
    ctx = context(elapsed=644, busy_intervals=(busy,))
    result = build_schedule(ctx)
    rests = [slot for slot in result.slots if slot.kind == "rest"]
    assert len(rests) == 2
    assert all(not overlaps(slot.interval, busy) for slot in rests)
    blocked = replace(ctx, busy_intervals=(Interval(at(8), at(18)),))
    assert any(w.code == "CRITICAL_REST_UNAVAILABLE" for w in build_schedule(blocked).warnings)


def test_external_meeting_does_not_count_as_required_break() -> None:
    left = task(kind="intellectual")
    right = task(1, kind="intellectual", duration=30)
    fixed = PlanSlot("task", Interval(at(8), at(9)), left.ref, preservation="past")
    ctx = context(
        left, right, now=at(9), fixed_slots=(fixed,), busy_intervals=(Interval(at(9), at(9, 30)),)
    )
    prepared = prepare_day(ctx)
    assert check_placement(prepared, right, Interval(at(9, 30), at(10))).reasons == (
        "INSUFFICIENT_BREAK",
    )
    check = check_placement(prepared, right, Interval(at(10), at(10, 30)))
    assert check.allowed
    assert [slot.interval for slot in check.required_breaks] == [Interval(at(9, 30), at(10))]


def test_final_snapshot_validation_rejects_task_in_external_busy_time() -> None:
    item = task(kind="routine")
    prepared = prepare_day(context(item, busy_intervals=(Interval(at(9), at(10)),)))
    with pytest.raises(ConstraintError, match="внешним событием"):
        summarize_day(prepared, placed_slots=(PlanSlot("task", Interval(at(9), at(10)), item.ref),))


def test_allowing_old_busy_conflicts_never_exempts_a_new_candidate_or_final_plan() -> None:
    selected, resident = task(kind="routine"), task(1, kind="routine")
    busy = Interval(at(9), at(10))
    prepared = prepare_day(context(selected, resident, busy_intervals=(busy,)))
    old = PlanSlot("task", busy, resident.ref)
    with pytest.raises(ConstraintError):
        check_placement(prepared, selected, Interval(at(10), at(11)), placed_slots=(old,))
    assert check_placement(
        prepared,
        selected,
        Interval(at(10), at(11)),
        placed_slots=(old,),
        allow_existing_busy_conflicts=True,
    ).allowed
    refusal = check_placement(
        prepared, selected, busy, placed_slots=(old,), allow_existing_busy_conflicts=True
    )
    assert "EXTERNAL_INTERVAL_OCCUPIED" in refusal.reasons
    with pytest.raises(ConstraintError):
        summarize_day(prepared, placed_slots=(old,))


def test_replan_moves_future_task_away_from_new_external_event() -> None:
    item = task(kind="routine", status="scheduled")
    old = PlanSlot("task", Interval(at(9), at(10)), item.ref)
    ctx = context(item, now=at(7), busy_intervals=(old.interval,))
    result = replan_remaining_day(ctx, (old,))
    work = next(slot for slot in result.plan.slots if slot.task == item.ref)
    assert not overlaps(work.interval, old.interval)
    assert result.changes[0].kind == "moved"


def test_recommendations_skip_fully_busy_future_day() -> None:
    first, second = future(), future(2)
    first = replace(first, busy_intervals=(Interval(at(8, day=first.day), at(18, day=first.day)),))
    ctx = context(
        task(kind="routine"), now=at(20), future_days=(first, second), allow_date_change=False
    )
    result = build_schedule(ctx)
    assert result.recommendations[0].to_date == DAY + timedelta(days=2)


def test_automatic_move_uses_free_time_on_next_available_future_day() -> None:
    first, second = future(), future(2)
    first = replace(first, busy_intervals=(Interval(at(8, day=first.day), at(18, day=first.day)),))
    second = replace(
        second,
        busy_intervals=(
            Interval(at(8, day=second.day), at(10, day=second.day)),
            Interval(at(12, day=second.day), at(18, day=second.day)),
        ),
    )
    result = build_schedule(context(task(), elapsed=14, future_days=(first, second)))
    assert result.moves[0].to_date == second.day
    target = result.future_plans[0]
    assert any(slot.task is not None for slot in target.slots)
    assert all(
        not overlaps(slot.interval, busy)
        for slot in target.slots
        if slot.task is not None
        for busy in second.busy_intervals
    )


def test_future_probe_respects_busy_time_even_when_total_capacity_is_enough() -> None:
    target = future()
    busy = (
        Interval(at(8, day=target.day), at(10, day=target.day)),
        Interval(at(11, day=target.day), at(18, day=target.day)),
    )
    target = replace(target, busy_intervals=busy)
    ctx = context(task(kind="routine"), now=at(20), future_days=(target,), allow_date_change=False)
    result = build_schedule(ctx)
    assert result.recommendations[0].to_date == target.day
    fragmented = replace(
        target,
        busy_intervals=(
            Interval(at(8, 30, day=target.day), at(9, day=target.day)),
            Interval(at(9, 30, day=target.day), at(18, day=target.day)),
        ),
    )
    assert not build_schedule(replace(ctx, future_days=(fragmented,))).recommendations
