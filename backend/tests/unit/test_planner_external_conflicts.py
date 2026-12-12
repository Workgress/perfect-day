from copy import deepcopy
from dataclasses import replace
from datetime import timedelta

import pytest

from app.modules.planner.constraints import check_placement, overlaps, prepare_day
from app.modules.planner.contracts import Interval
from app.modules.planner.engine import build_schedule
from app.modules.planner.replan import replan_remaining_day
from app.modules.schedule.placement import check_selected_placement
from tests.unit.test_planner_policy import future
from tests.unit.test_planner_replan import DAY, at, context, slot, task


@pytest.mark.parametrize("protection", ["pinned", "started", "done", "past"])
def test_replan_preserves_protected_interval_and_explains_external_conflict(
    protection: str,
) -> None:
    hour = 14 if protection in {"pinned", "done"} else 9
    now = (
        at(7)
        if protection in {"pinned", "done"}
        else at(9, 10)
        if protection == "started"
        else at(10)
    )
    protected = task(
        status="done" if protection == "done" else "scheduled",
        is_pinned=protection == "pinned",
        pinned_start=at(hour) if protection == "pinned" else None,
        actual_start=at(9) if protection == "started" else None,
    )
    resident = task(1)
    previous = slot(protected, hour)
    ctx = context(protected, resident, now=now, busy_intervals=(previous.interval,))
    before = deepcopy(ctx)

    result = replan_remaining_day(ctx, (previous,))

    saved = next(item for item in result.plan.slots if item.task == protected.ref)
    assert replace(saved, preservation=None) == previous
    assert saved.preservation == protection
    conflicts = [item for item in result.plan.warnings if item.code == "EXTERNAL_EVENT_CONFLICT"]
    assert len(conflicts) == 1 and conflicts[0].task == protected.ref
    assert conflicts[0].level == "warning" and "Интервал задачи сохранён" in conflicts[0].message
    assert f"{hour:02}:00 +0000" in conflicts[0].message
    assert all(change.task != protected.ref for change in result.changes)
    assert all(
        not overlaps(item.interval, previous.interval)
        for item in result.plan.slots
        if item.task == resident.ref
    )
    assert ctx == before and replan_remaining_day(ctx, (previous,)) == result


def test_future_pin_conflict_is_a_warning_but_a_new_placement_is_still_refused() -> None:
    pinned = task(is_pinned=True, pinned_start=at(14))
    ctx = context(pinned, now=at(7), busy_intervals=(Interval(at(14), at(15)),))
    result = build_schedule(ctx)
    assert result.slots[1].task == pinned.ref
    assert any(item.code == "EXTERNAL_EVENT_CONFLICT" for item in result.warnings)
    refusal = check_selected_placement(ctx, pinned, Interval(at(14), at(14, 30)), ())
    assert [item.code for item in refusal] == ["EXTERNAL_INTERVAL_OCCUPIED"]


def test_conflict_warning_disappears_when_occupancy_is_removed_without_changing_history() -> None:
    pinned = task(is_pinned=True, pinned_start=at(14))
    previous = slot(pinned, 14)
    ctx = context(pinned, now=at(7), busy_intervals=(previous.interval,))
    conflict = replan_remaining_day(ctx, (previous,))
    clear = replan_remaining_day(replace(ctx, busy_intervals=()), (previous,))
    assert conflict.plan.slots == clear.plan.slots
    assert any(item.code == "EXTERNAL_EVENT_CONFLICT" for item in conflict.plan.warnings)
    assert not any(item.code == "EXTERNAL_EVENT_CONFLICT" for item in clear.plan.warnings)


def test_busy_break_between_saved_pins_warns_without_inventing_a_free_break() -> None:
    left = task(kind="intellectual", is_pinned=True, pinned_start=at(9))
    right = task(1, kind="intellectual", is_pinned=True, pinned_start=at(10))
    previous = slot(left, 9), slot(right, 10)
    busy = Interval(at(9, 30), at(10))
    ctx = context(left, right, now=at(7), busy_intervals=(busy,))
    result = replan_remaining_day(ctx, previous)
    assert not result.changes
    assert not any(item.kind == "break" for item in result.plan.slots)
    warning = next(item for item in result.plan.warnings if item.code == "EXTERNAL_BREAK_CONFLICT")
    assert warning.task == right.ref and "перерыва" in warning.message


def test_break_conflict_exemption_does_not_allow_new_work_without_a_break() -> None:
    left = task(kind="intellectual", is_pinned=True, pinned_start=at(9))
    incoming = task(1, kind="intellectual")
    ctx = context(left, incoming, now=at(7), busy_intervals=(Interval(at(9, 30), at(10)),))
    prepared = prepare_day(ctx)
    assert check_placement(prepared, incoming, Interval(at(10), at(10, 30))).reasons == (
        "INSUFFICIENT_BREAK",
    )


def test_busy_gap_does_not_reset_continuous_work_or_invalidate_later_saved_pins() -> None:
    left = task(duration=60, is_pinned=True, pinned_start=at(8))
    middle = task(1, duration=60, is_pinned=True, pinned_start=at(9, 30))
    right = task(2, is_pinned=True, pinned_start=at(10, 30))
    incoming = task(3)
    previous = slot(left, 8), slot(middle, 9, 30), slot(right, 10, 30)
    ctx = context(
        left, middle, right, incoming, now=at(7), busy_intervals=(Interval(at(9), at(9, 30)),)
    )
    prepared = prepare_day(replace(ctx, tasks=(left, middle, incoming)))
    assert check_placement(prepared, incoming, Interval(at(10, 30), at(11))).reasons == (
        "INSUFFICIENT_BREAK",
    )
    result = replan_remaining_day(replace(ctx, tasks=(left, middle, right)), previous)
    assert not result.changes
    assert any(
        item.code == "EXTERNAL_BREAK_CONFLICT" and item.task == right.ref
        for item in result.plan.warnings
    )


@pytest.mark.parametrize("conflict", ["task", "break"])
@pytest.mark.parametrize("automatic", [False, True])
def test_future_day_with_unresolved_protected_conflict_is_skipped(
    conflict: str, automatic: bool
) -> None:
    target_day = DAY + timedelta(days=1)
    pinned = task(1, kind="intellectual", is_pinned=True, pinned_start=at(9, day=target_day))
    residents = (pinned,)
    busy = Interval(at(9, day=target_day), at(9, 30, day=target_day))
    if conflict == "break":
        residents = (
            *residents,
            task(2, kind="intellectual", is_pinned=True, pinned_start=at(10, day=target_day)),
        )
        busy = Interval(at(9, 30, day=target_day), at(10, day=target_day))
    first = replace(future(1, *residents), busy_intervals=(busy,))
    incoming = task(duration=60, kind="intellectual" if automatic else "routine")
    ctx = context(
        incoming,
        now=at(7) if automatic else at(20),
        elapsed=14 if automatic else 2,
        allow_date_change=automatic,
        future_days=(first, future(2)),
    )
    result = build_schedule(ctx)
    suggestions = result.moves if automatic else result.recommendations
    assert suggestions[0].to_date == DAY + timedelta(days=2)
