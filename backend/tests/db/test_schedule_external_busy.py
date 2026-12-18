from datetime import datetime, time, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import FrozenClock
from app.modules.imported_events.models import ImportedEvent
from app.modules.schedule.models import ScheduleTrigger
from app.modules.schedule.service import ScheduleService
from app.modules.users.models import UserProfile
from tests.db.factories import make_task
from tests.db.test_schedule_service import CLOCK, DAY, counts, request, setup_user

pytestmark = pytest.mark.docker


@pytest.mark.parametrize("timezone", ["UTC", "Asia/Yekaterinburg"])
async def test_replan_reads_local_day_busy_time_and_persists_only_free_task_window(
    session: AsyncSession, timezone: str
) -> None:
    owner = await setup_user(session, completed=True)
    profile = await session.get(UserProfile, owner.id)
    assert profile is not None
    profile.timezone = timezone
    tz = ZoneInfo(timezone)
    start = datetime.combine(DAY, time.min, tz)
    free_start = datetime.combine(DAY, time(10), tz)
    free_end = datetime.combine(DAY, time(11), tz)
    end = start + timedelta(days=1)
    session.add_all(
        ImportedEvent(
            user_id=owner.id,
            source_id="calendar",
            external_id=str(index),
            start_at=left,
            end_at=right,
        )
        for index, (left, right) in enumerate(((start, free_start), (free_end, end)))
    )
    item = await make_task(session, owner, planned_date=DAY, type="routine")
    clock = FrozenClock(datetime.combine(DAY, time(7), tz))

    result = await ScheduleService(session, clock).replan(
        owner.id, DAY, ScheduleTrigger.MANUAL_EDIT
    )

    assert not result.plan.unscheduled
    work = next(slot for slot in result.plan.slots if slot.task is not None)
    assert work.task.task_id == item.id
    assert work.interval.start == free_start and work.interval.end == free_end
    assert result.plan.metrics.capacity_min == 60
    assert await counts(session, owner.id) == (1, 1, 0)


async def test_preview_reads_all_day_busy_without_writing_a_plan(session: AsyncSession) -> None:
    owner = await setup_user(session)
    start = CLOCK.now().replace(hour=0)
    session.add(
        ImportedEvent(
            user_id=owner.id,
            source_id="calendar",
            external_id=str(uuid4()),
            start_at=start,
            end_at=start + timedelta(days=1),
        )
    )
    await session.flush()

    preview = await ScheduleService(session, CLOCK).preview(owner.id, request(60))

    assert preview.unscheduled_task_indexes == [0]
    assert await counts(session, owner.id) == (0, 0, 0)


async def test_replan_reads_future_busy_time_before_recommending_a_date(
    session: AsyncSession,
) -> None:
    owner = await setup_user(session, completed=True)
    start = CLOCK.now().replace(hour=0)
    session.add(
        ImportedEvent(
            user_id=owner.id,
            source_id="calendar",
            external_id="two-days",
            start_at=start,
            end_at=start + timedelta(days=2),
        )
    )
    await make_task(session, owner, planned_date=DAY, type="routine")

    result = await ScheduleService(session, CLOCK).replan(
        owner.id, DAY, ScheduleTrigger.MANUAL_EDIT
    )

    assert len(result.plan.unscheduled) == 1
    assert result.plan.recommendations[0].to_date == DAY + timedelta(days=2)
