import pytest

from app.core.errors import AppError
from app.modules.schedule.local_plan import plan_local_day
from tests.unit.test_planner_replan import at, context, find_task, slot, task


def test_selected_creation_preserves_resident_task_at_its_saved_time() -> None:
    resident = task(status="scheduled")
    new = task(1)
    old_slot = slot(resident, 15)

    plan = plan_local_day(context(resident, new), (old_slot,), task=new, start_at=at(14, 3))

    created = find_task(plan.slots, new.ref)
    assert created.interval.start == at(14, 3) and created.interval.end == at(14, 33)
    assert not created.is_pinned
    assert find_task(plan.slots, resident.ref) == old_slot
    assert [change.task for change in plan.status_changes] == [new.ref]
    assert plan.metrics.planned_min == 60


@pytest.mark.parametrize(
    ("start", "error", "reason"),
    [
        (at(9), "TASK_PLACEMENT_NOT_ALLOWED", "PAST_START"),
        (at(12), "INTERVAL_OCCUPIED", "INTERVAL_OCCUPIED"),
        (at(15), "INTERVAL_OCCUPIED", "INTERVAL_OCCUPIED"),
        (at(16), "TASK_PLACEMENT_NOT_ALLOWED", "DEADLINE_EXCEEDED"),
        (at(23, 45), "TASK_PLACEMENT_NOT_ALLOWED", "OUTSIDE_SELECTED_DATE"),
    ],
)
def test_selected_creation_rejects_an_invalid_interval(start, error, reason) -> None:
    resident = task(status="scheduled")
    new = task(1, deadline=at(16))
    with pytest.raises(AppError) as caught:
        plan_local_day(context(resident, new), (slot(resident, 15),), task=new, start_at=start)
    assert caught.value.body.code == error
    assert caught.value.body.details["reason_code"] == reason


def test_automatic_creation_does_not_schedule_older_pending_tasks() -> None:
    older, new = task(), task(1)
    plan = plan_local_day(context(older, new), (), task=new)

    assert {item.task for item in plan.slots if item.task} == {new.ref}
    assert [item.task for item in plan.unscheduled] == [older.ref]
    assert [item.task for item in plan.status_changes] == [new.ref]


def test_automatic_creation_with_no_fit_leaves_new_task_pending() -> None:
    resident = task(duration=60, status="scheduled")
    new = task(1, deadline=at(11))
    resident_slot = slot(resident, 10)
    plan = plan_local_day(context(resident, new), (resident_slot,), task=new)

    assert not plan.status_changes and not plan.moves
    assert find_task(plan.slots, resident.ref).interval == resident_slot.interval
    assert [item.task for item in plan.unscheduled] == [new.ref]
