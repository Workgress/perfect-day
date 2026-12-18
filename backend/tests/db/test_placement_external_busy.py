from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.time import FrozenClock
from app.modules.imported_events.models import ImportedEvent
from app.modules.planner.contracts import Interval
from app.modules.schedule.models import ScheduleTrigger
from app.modules.schedule.planning_schemas import PlacementCheckRequest
from app.modules.schedule.service import ScheduleService
from app.modules.tasks.placement_schemas import TaskMoveRequest, TaskPinRequest, TaskStartNowRequest
from app.modules.tasks.placement_service import TaskPlacementService
from app.modules.users.models import UserProfile
from app.modules.users.service import ProfileValidationError
from tests.db.factories import make_schedule, make_slot, make_task
from tests.db.test_schedule_service import DAY, setup_user
from tests.db.test_task_pin import at, command, seed
from tests.db.test_task_schedule_updates import snapshot

pytestmark = pytest.mark.docker


@pytest.mark.parametrize("operation", ["check", "replan", "move"])
@pytest.mark.parametrize(
    "invalid_day, timezone, code",
    [
        (date.max, "UTC", "DATE_RANGE_UNSUPPORTED"),
        (date(2011, 12, 30), "Pacific/Apia", "LOCAL_DATE_NONEXISTENT"),
    ],
)
async def test_busy_day_boundary_errors_are_reported_as_validation_errors(
    session: AsyncSession, operation: str, invalid_day: date, timezone: str, code: str
) -> None:
    user = await setup_user(session, completed=True)
    profile = await session.get(UserProfile, user.id)
    assert profile is not None
    profile.timezone = timezone
    task = await make_task(session, user, planned_date=invalid_day, type="routine", duration_min=30)
    owner, task_id, version = user.id, task.id, task.version
    await session.commit()
    clock = FrozenClock(datetime(2000, 1, 1, tzinfo=UTC))
    scheduler = ScheduleService(session, clock)
    start = datetime.combine(invalid_day, time(10), UTC)
    with pytest.raises(ProfileValidationError) as error:
        if operation == "check":
            async with session.begin():
                await scheduler.check_placement(
                    owner,
                    PlacementCheckRequest(
                        task_id=task_id,
                        version=version,
                        planned_date=invalid_day,
                        start_at=start,
                        end_at=start + timedelta(minutes=30),
                    ),
                )
        elif operation == "replan":
            async with session.begin():
                await scheduler.replan(owner, invalid_day, ScheduleTrigger.MANUAL_EDIT)
        else:
            await TaskPlacementService(session, clock, scheduler).move(
                owner,
                task_id,
                TaskMoveRequest(
                    planned_date=invalid_day,
                    start_at=start,
                    version=version,
                    schedule_versions={invalid_day: 0},
                ),
            )
    assert error.value.code == code and error.value.field == "planned_date"


async def test_manual_move_and_pin_preserve_another_old_placement_that_is_newly_busy(
    session: AsyncSession,
) -> None:
    user = await setup_user(session, completed=True)
    selected = await make_task(session, user, planned_date=DAY, type="routine", duration_min=30)
    resident = await make_task(session, user, planned_date=DAY, type="routine", duration_min=30)
    plan = await make_schedule(session, user, date=DAY)
    await make_slot(session, plan, resident, start_at=at(14), end_at=at(14, 30))
    busy = Interval(at(14), at(14, 30))
    session.add(
        ImportedEvent(
            user_id=user.id,
            source_id="calendar",
            external_id="new-meeting",
            start_at=busy.start,
            end_at=busy.end,
        )
    )
    owner, task_id, version, resident_id = user.id, selected.id, selected.version, resident.id
    await session.commit()
    clock = FrozenClock(at(7))
    scheduler = ScheduleService(session, clock)
    async with session.begin():
        check = await scheduler.check_placement(
            owner,
            PlacementCheckRequest(
                task_id=task_id,
                version=version,
                planned_date=DAY,
                start_at=at(10),
                end_at=at(10, 30),
            ),
        )
        assert check.allowed
    placement = TaskPlacementService(session, clock, scheduler)
    moved = await placement.move(
        owner,
        task_id,
        TaskMoveRequest(
            planned_date=DAY, start_at=at(10), version=version, schedule_versions={DAY: 1}
        ),
    )
    assert not moved.is_pinned
    pinned = await placement.pin(owner, task_id, command(moved, start=at(10), versions={DAY: 2}))
    assert pinned.is_pinned and pinned.pinned_start == at(10)
    async with session.begin():
        current = (await scheduler.repository.active(owner, (DAY,)))[DAY]
        assert current.version == 3
        retained = next(slot for slot in current.slots if slot.task_id == resident_id)
        assert (retained.start_at, retained.end_at) == (busy.start, busy.end)
        selected_slot = next(slot for slot in current.slots if slot.task_id == task_id)
        assert (selected_slot.start_at, selected_slot.end_at) == (at(10), at(10, 30))


@pytest.mark.parametrize("operation", ["pin", "move", "start_now"])
async def test_save_rechecks_events_imported_after_successful_placement_check(
    session: AsyncSession, operation: str
) -> None:
    start = at(9, 7)
    if operation == "pin":
        owner, task, _, _ = await seed(session)
        plan_version = 1
        clock = FrozenClock(start - timedelta(minutes=1))
    else:
        user = await setup_user(session, completed=True)
        task = await make_task(session, user, planned_date=DAY, type="routine", duration_min=30)
        owner = user.id
        await session.commit()
        plan_version = 0
        clock = FrozenClock(start)
    task_id, version = task.id, task.version
    scheduler = ScheduleService(session, clock)
    check = PlacementCheckRequest(
        task_id=task_id,
        version=version,
        planned_date=DAY,
        start_at=start,
        end_at=start + timedelta(minutes=30),
    )
    async with session.begin():
        assert (await scheduler.check_placement(owner, check)).allowed

    async with session.begin():
        session.add(
            ImportedEvent(
                user_id=owner,
                source_id="calendar",
                external_id="new-meeting",
                start_at=at(9, 10),
                end_at=at(9, 20),
            )
        )
    before = await snapshot(session)
    async with session.begin():
        refused = await scheduler.check_placement(owner, check)
        assert not refused.allowed
        assert [reason.code for reason in refused.reasons] == ["EXTERNAL_INTERVAL_OCCUPIED"]
        assert refused.reasons[0].conflicting_task_id is None
    assert await snapshot(session) == before
    events = []

    async def notify(event):
        events.append(event)

    placement = TaskPlacementService(session, clock, scheduler, notify)
    body = {"version": version, "schedule_versions": {DAY: plan_version}}
    with pytest.raises(AppError) as error:
        if operation == "start_now":
            await placement.start_now(owner, task_id, TaskStartNowRequest(**body))
        else:
            request_type = TaskPinRequest if operation == "pin" else TaskMoveRequest
            await getattr(placement, operation)(
                owner, task_id, request_type(planned_date=DAY, start_at=start, **body)
            )
    assert error.value.body.code == "TASK_MOVE_NOT_ALLOWED"
    assert error.value.body.details["reason_code"] == "EXTERNAL_INTERVAL_OCCUPIED"
    assert "09:10" in error.value.body.message and "09:20" in error.value.body.message
    assert not events and await snapshot(session) == before


async def test_start_now_rechecks_busy_time_even_at_saved_pin_start(session: AsyncSession) -> None:
    owner, task, placement, events = await seed(session)
    pinned = await placement.pin(owner, task.id, command(task))
    async with session.begin():
        session.add(
            ImportedEvent(
                user_id=owner,
                source_id="calendar",
                external_id="new-meeting",
                start_at=at(9, 10),
                end_at=at(9, 20),
            )
        )
    placement.clock = placement.scheduler.clock = FrozenClock(at(9, 7))
    before = await snapshot(session)
    with pytest.raises(AppError) as error:
        await placement.start_now(
            owner, task.id, TaskStartNowRequest(version=pinned.version, schedule_versions={DAY: 2})
        )
    assert error.value.body.details["reason_code"] == "EXTERNAL_INTERVAL_OCCUPIED"
    assert len(events) == 1 and await snapshot(session) == before


@pytest.mark.parametrize("case", ["ends_at_start", "starts_at_end", "cancelled", "free"])
async def test_pin_accepts_touching_or_nonblocking_imported_events(
    session: AsyncSession, case: str
) -> None:
    owner, task, placement, events = await seed(session)
    start, end = at(9, 10), at(9, 20)
    if case == "ends_at_start":
        start, end = at(8, 37), at(9, 7)
    elif case == "starts_at_end":
        start, end = at(9, 37), at(10, 7)
    async with session.begin():
        session.add(
            ImportedEvent(
                user_id=owner,
                source_id="calendar",
                external_id="meeting",
                start_at=start,
                end_at=end,
                is_busy=case != "free",
                is_cancelled=case == "cancelled",
            )
        )
    pinned = await placement.pin(owner, task.id, command(task))
    assert pinned.is_pinned and pinned.pinned_start == at(9, 7)
    assert len(events) == 1


async def test_manual_transfer_checks_busy_time_on_target_local_day(
    session: AsyncSession,
) -> None:
    user = await setup_user(session, completed=True)
    profile = await session.get(UserProfile, user.id)
    assert profile is not None
    profile.timezone = "Asia/Yekaterinburg"
    profile.work_start = profile.wake_time = time.min
    task = await make_task(session, user, planned_date=DAY, type="routine", duration_min=30)
    owner, task_id, version = user.id, task.id, task.version
    target = DAY + timedelta(days=1)
    # 01:00 on the target local day is still the previous date in UTC.
    start = at(20).astimezone(ZoneInfo("Asia/Yekaterinburg"))
    session.add(
        ImportedEvent(
            user_id=owner,
            source_id="calendar",
            external_id="overnight",
            start_at=start,
            end_at=start + timedelta(minutes=30),
        )
    )
    await session.commit()
    clock = FrozenClock(at(7))
    placement = TaskPlacementService(session, clock, ScheduleService(session, clock))
    before = await snapshot(session)
    with pytest.raises(AppError) as error:
        await placement.move(
            owner,
            task_id,
            TaskMoveRequest(
                planned_date=target,
                start_at=start,
                version=version,
                schedule_versions={DAY: 0, target: 0},
            ),
        )
    assert error.value.body.details["reason_code"] == "EXTERNAL_INTERVAL_OCCUPIED"
    assert "01:00 +0500" in error.value.body.message
    assert await snapshot(session) == before
