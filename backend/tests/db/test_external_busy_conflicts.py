from copy import deepcopy

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import FrozenClock
from app.modules.imported_events.models import ImportedEvent
from app.modules.schedule.models import Schedule, ScheduleTrigger
from app.modules.schedule.reader import ScheduleReader
from app.modules.tasks.models import Task, TaskStatus
from app.modules.tasks.placement_schemas import TaskStartNowRequest
from tests.db.test_schedule_service import DAY
from tests.db.test_task_pin import at, command, seed

pytestmark = pytest.mark.docker


def slot_snapshot(plan: Schedule) -> tuple:
    return tuple(
        (
            slot.task_id,
            slot.start_at,
            slot.end_at,
            slot.is_pinned,
            slot.score,
            tuple(slot.reason_codes),
            slot.explanation,
        )
        for slot in plan.slots
    )


@pytest.mark.parametrize("protection", ["pinned", "started", "done", "past"])
async def test_external_conflict_is_saved_without_rewriting_protected_task_or_old_plan(
    session: AsyncSession, protection: str
) -> None:
    owner, task, placement, _events = await seed(session)
    pinned = await placement.pin(owner, task.id, command(task))
    if protection == "started":
        placement.clock = placement.scheduler.clock = FrozenClock(at(9, 7))
        await placement.start_now(
            owner, task.id, TaskStartNowRequest(version=pinned.version, schedule_versions={DAY: 2})
        )
        placement.scheduler.clock = FrozenClock(at(9, 10))
    elif protection == "past":
        placement.scheduler.clock = FrozenClock(at(10))
    elif protection == "done":
        async with session.begin():
            stored = await session.get(Task, task.id)
            assert stored is not None
            stored.status = TaskStatus.DONE
            stored.completed_at = placement.clock.now()

    async with session.begin():
        old = (await placement.scheduler.repository.active(owner, (DAY,)))[DAY]
        old_id, old_version = old.id, old.version
        old_summary, old_slots = deepcopy(old.summary), slot_snapshot(old)
        stored = await session.get(Task, task.id)
        assert stored is not None
        old_task = (stored.version, stored.status, stored.pinned_start, stored.actual_start)
        imported = ImportedEvent(
            user_id=owner,
            source_id="calendar",
            external_id="new-meeting",
            start_at=at(9, 10),
            end_at=at(9, 20),
        )
        session.add(imported)

    async with session.begin():
        result = await placement.scheduler.replan(owner, DAY, ScheduleTrigger.MANUAL_EDIT)
        assert not result.changes
        warning = next(
            item for item in result.plan.warnings if item.code == "EXTERNAL_EVENT_CONFLICT"
        )
        assert warning.task.task_id == task.id
        current = (await placement.scheduler.repository.active(owner, (DAY,)))[DAY]
        assert current.version == old_version + 1 and slot_snapshot(current) == old_slots
        conflict_id, conflict_summary = current.id, deepcopy(current.summary)
        previous = await session.get(Schedule, old_id)
        assert previous is not None and not previous.is_active
        assert previous.summary == old_summary and slot_snapshot(previous) == old_slots
        stored = await session.get(Task, task.id)
        assert (stored.version, stored.status, stored.pinned_start, stored.actual_start) == old_task
        document = await ScheduleReader(session).get(owner, DAY)
        assert document is not None
        public = next(item for item in document.warnings if item.code == "EXTERNAL_EVENT_CONFLICT")
        assert public.task_id == task.id and public.message == warning.message

    async with session.begin():
        imported.is_cancelled = True
    async with session.begin():
        cleared = await placement.scheduler.replan(owner, DAY, ScheduleTrigger.MANUAL_EDIT)
        assert not any(item.code == "EXTERNAL_EVENT_CONFLICT" for item in cleared.plan.warnings)
        previous = await session.get(Schedule, conflict_id)
        assert previous is not None and previous.summary == conflict_summary
