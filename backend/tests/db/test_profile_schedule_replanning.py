import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, time, timedelta
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.errors import AppError
from app.core.time import FrozenClock
from app.modules.schedule.models import Schedule, ScheduleSlot, ScheduleTrigger
from app.modules.schedule.reader import ScheduleReader
from app.modules.schedule.repository import ScheduleRepository
from app.modules.schedule.service import ScheduleService
from app.modules.tasks.models import Task, TaskStatus
from app.modules.tasks.schemas import TaskCreate
from app.modules.tasks.service import TaskService
from app.modules.users.models import User, UserProfile
from app.modules.users.schemas import ProfilePatch
from app.modules.users.service import ProfileService
from tests.db.factories import make_task
from tests.db.test_schedule_service import CLOCK, DAY, setup_user

pytestmark = pytest.mark.docker


async def snapshot(session: AsyncSession, owner: UUID) -> list[list[dict]]:
    result = []
    for model in (UserProfile, Task, Schedule):
        rows = await session.execute(
            select(model.__table__)
            .where(model.user_id == owner)
            .order_by(*model.__table__.primary_key.columns)
        )
        result.append([dict(row) for row in rows.mappings()])
    slots = await session.execute(
        select(ScheduleSlot.__table__)
        .join(Schedule)
        .where(Schedule.user_id == owner)
        .order_by(ScheduleSlot.id)
    )
    result.append([dict(row) for row in slots.mappings()])
    return result


async def test_profile_update_refreshes_all_open_days_and_leaves_closed_history_unchanged(
    session: AsyncSession,
) -> None:
    user = await setup_user(session, completed=True)
    owner = user.id
    days = (DAY - timedelta(days=1), DAY, DAY + timedelta(days=1), DAY + timedelta(days=30))
    for day in days:
        await make_task(session, user, type="routine", duration_min=30, planned_date=day)
        clock = FrozenClock(datetime.combine(day, time(7), UTC))
        await ScheduleService(session, clock).replan(owner, day, ScheduleTrigger.INITIAL)
    repository = ScheduleRepository(session)
    old = await repository.active(owner, days)
    old_ids = {day: row.id for day, row in old.items()}
    original_history = await ScheduleReader(session).get(owner, days[0])
    await session.commit()
    profiles = ProfileService(session, CLOCK)
    notifications = AsyncMock()
    result = await profiles.patch_document(
        owner,
        ProfilePatch(work_end=time(17)),
        notifications,
        ScheduleService(session, CLOCK).profile_changed,
    )
    assert result.profile.work_end == time(17)
    notifications.assert_awaited_once()
    assert await ScheduleReader(session).get(owner, days[0]) == original_history
    active = await repository.active(owner, days)
    assert active[days[0]].id == old_ids[days[0]]
    for day in days[1:]:
        assert active[day].version == 2 and active[day].id != old_ids[day]
        plan = await ScheduleReader(session).get(owner, day)
        assert plan is not None
        assert all(slot.end_at <= datetime.combine(day, time(17), UTC) for slot in plan.slots)
    all_tasks = list(await session.scalars(select(Task).where(Task.user_id == owner)))
    assert {task.planned_date for task in all_tasks} == set(days)


async def test_name_change_keeps_all_schedule_versions(session: AsyncSession) -> None:
    user = await setup_user(session, completed=True)
    owner = user.id
    await make_task(session, user, type="routine", planned_date=DAY)
    scheduler = ScheduleService(session, CLOCK)
    await scheduler.replan(owner, DAY, ScheduleTrigger.INITIAL)
    original = await ScheduleReader(session).get(owner, DAY)
    await session.commit()
    await ProfileService(session, CLOCK).patch_document(
        owner, ProfilePatch(display_name="Новое имя"), AsyncMock(), scheduler.profile_changed
    )
    assert await ScheduleReader(session).get(owner, DAY) == original


@pytest.mark.parametrize(
    "patch,reason",
    [
        ({"work_end": "15:00:00"}, "OUTSIDE_WORK_WINDOW"),
        ({"wake_time": "17:00:00"}, "OUTSIDE_WORK_WINDOW"),
        ({"sleep_time": "15:00:00"}, "OUTSIDE_WORK_WINDOW"),
        ({"work_days": []}, "OUTSIDE_WORK_WINDOW"),
        ({"lunch_start": "15:30:00", "lunch_duration_min": 120}, "INTERVAL_OCCUPIED"),
    ],
)
async def test_future_pin_conflict_rolls_back_profile_and_all_preceding_replans(
    session: AsyncSession,
    patch: dict[str, object],
    reason: str,
) -> None:
    user = await setup_user(session, completed=True)
    owner = user.id
    future = DAY + timedelta(days=30)
    for day in (DAY, future):
        await make_task(
            session,
            user,
            type="routine",
            planned_date=day,
            is_pinned=day == future,
            pinned_start=datetime.combine(day, time(16), UTC) if day == future else None,
        )
        await ScheduleService(session, CLOCK).replan(owner, day, ScheduleTrigger.INITIAL)
    before = await snapshot(session, owner)
    await session.commit()
    notifications = AsyncMock()
    with pytest.raises(AppError) as error:
        await ProfileService(session, CLOCK).patch_document(
            owner,
            ProfilePatch.model_validate(patch),
            notifications,
            ScheduleService(session, CLOCK).profile_changed,
        )
    assert error.value.body.code == "PROFILE_SCHEDULE_CONFLICT"
    assert error.value.body.details["planned_date"] == future.isoformat()
    assert error.value.body.details["reason_code"] == reason
    assert error.value.body.details["task_id"] is not None
    notifications.assert_not_awaited()
    assert await snapshot(session, owner) == before


async def test_started_and_completed_slots_survive_new_work_window(session: AsyncSession) -> None:
    user = await setup_user(session, completed=True)
    owner = user.id
    rows = []
    for hour in (8, 10, 14):
        rows.append(
            await make_task(
                session,
                user,
                type="routine",
                duration_min=30,
                planned_date=DAY,
                is_pinned=True,
                pinned_start=datetime.combine(DAY, time(hour), UTC),
            )
        )
    await ScheduleService(session, CLOCK).replan(owner, DAY, ScheduleTrigger.INITIAL)
    rows[0].status = TaskStatus.DONE
    rows[0].completed_at = datetime.combine(DAY, time(8, 30), UTC)
    rows[1].actual_start = datetime.combine(DAY, time(10), UTC)
    original = await ScheduleReader(session).get(owner, DAY)
    protected = {
        slot.task_id: (slot.start_at, slot.end_at) for slot in original.slots if slot.task_id
    }
    await session.commit()
    clock = FrozenClock(datetime.combine(DAY, time(10, 15), UTC))
    await ProfileService(session, clock).patch_document(
        owner,
        ProfilePatch(work_start=time(11), work_end=time(17), lunch_start=time(13)),
        AsyncMock(),
        ScheduleService(session, clock).profile_changed,
    )
    current = await ScheduleReader(session).get(owner, DAY)
    assert {
        slot.task_id: (slot.start_at, slot.end_at) for slot in current.slots if slot.task_id
    } == protected


async def test_timezone_change_preserves_old_versions_and_recalculates_open_plans(
    session: AsyncSession,
) -> None:
    user = await setup_user(session, completed=True)
    owner = user.id
    await make_task(session, user, type="routine", duration_min=30, planned_date=DAY)
    scheduler = ScheduleService(session, CLOCK)
    await scheduler.replan(owner, DAY, ScheduleTrigger.INITIAL)
    old = await ScheduleReader(session).get(owner, DAY)
    await session.commit()
    await ProfileService(session, CLOCK).patch_document(
        owner,
        ProfilePatch(timezone="Asia/Yekaterinburg"),
        AsyncMock(),
        scheduler.profile_changed,
    )
    current = await ScheduleReader(session).get(owner, DAY)
    assert current.timezone == "Asia/Yekaterinburg" and current.version == old.version + 1
    assert current.planned_date == old.planned_date
    assert all(slot.end_at <= datetime.combine(DAY, time(13), UTC) for slot in current.slots)
    restored = await ScheduleRepository(session).result(owner, old.id)
    assert restored.timezone == "UTC"
    assert [(slot.interval.start, slot.interval.end) for slot in restored.slots] == [
        (slot.start_at, slot.end_at) for slot in old.slots
    ]


async def test_timezone_conflict_keeps_absolute_pin_and_profile_unchanged(
    session: AsyncSession,
) -> None:
    user = await setup_user(session, completed=True)
    owner = user.id
    await ProfileService(session, CLOCK).update_profile(owner, ProfilePatch(work_end=time(23)))
    await make_task(
        session,
        user,
        type="routine",
        duration_min=30,
        planned_date=DAY,
        is_pinned=True,
        pinned_start=datetime.combine(DAY, time(22), UTC),
    )
    scheduler = ScheduleService(session, CLOCK)
    await scheduler.replan(owner, DAY, ScheduleTrigger.INITIAL)
    before = await snapshot(session, owner)
    await session.commit()
    with pytest.raises(AppError) as error:
        await ProfileService(session, CLOCK).patch_document(
            owner,
            ProfilePatch(timezone="Asia/Yekaterinburg"),
            AsyncMock(),
            scheduler.profile_changed,
        )
    assert error.value.body.code == "PROFILE_SCHEDULE_CONFLICT"
    assert error.value.body.details["reason_code"] == "FIXED_OUTSIDE_DAY"
    assert await snapshot(session, owner) == before


async def test_timezone_cannot_replace_closed_plan_when_local_date_moves_back(
    session: AsyncSession,
) -> None:
    user = await setup_user(session, completed=True)
    owner = user.id
    await ProfileService(session, CLOCK).update_profile(
        owner, ProfilePatch(timezone="Pacific/Kiritimati")
    )
    day = DAY - timedelta(days=1)
    await make_task(session, user, type="routine", duration_min=30, planned_date=day)
    clock = FrozenClock(datetime.combine(day, time.min, UTC))
    await ScheduleService(session, clock).replan(owner, day, ScheduleTrigger.INITIAL)
    before = await snapshot(session, owner)
    await session.commit()
    with pytest.raises(AppError) as error:
        await ProfileService(session, CLOCK).patch_document(
            owner,
            ProfilePatch(timezone="Etc/GMT+12"),
            AsyncMock(),
            ScheduleService(session, CLOCK).profile_changed,
        )
    assert error.value.body.code == "PROFILE_SCHEDULE_CONFLICT"
    assert error.value.body.details["reason_code"] == "CLOSED_DAY_IN_NEW_TIMEZONE"
    assert await snapshot(session, owner) == before


async def test_new_break_rules_cannot_silently_move_pinned_tasks(session: AsyncSession) -> None:
    user = await setup_user(session, completed=True)
    owner = user.id
    day = DAY + timedelta(days=30)
    for hour, minute, duration in ((14, 0, 60), (15, 15, 30)):
        await make_task(
            session,
            user,
            type="routine",
            duration_min=duration,
            planned_date=day,
            is_pinned=True,
            pinned_start=datetime.combine(day, time(hour, minute), UTC),
        )
    scheduler = ScheduleService(session, CLOCK)
    await scheduler.replan(owner, day, ScheduleTrigger.INITIAL)
    before = await snapshot(session, owner)
    await session.commit()
    with pytest.raises(AppError) as error:
        await ProfileService(session, CLOCK).patch_document(
            owner,
            ProfilePatch(short_break_after_min=45, short_break_duration_min=20),
            AsyncMock(),
            scheduler.profile_changed,
        )
    assert error.value.body.code == "PROFILE_SCHEDULE_CONFLICT"
    assert error.value.body.details["reason_code"] == "INSUFFICIENT_BREAK"
    assert await snapshot(session, owner) == before


@pytest.fixture
async def committed_owner(engine: AsyncEngine) -> AsyncIterator[UUID]:
    async with AsyncSession(engine, expire_on_commit=False) as session:
        user = await setup_user(session, completed=True)
        owner = user.id
        await make_task(session, user, type="routine", duration_min=30, planned_date=DAY)
        await ScheduleService(session, CLOCK).replan(owner, DAY, ScheduleTrigger.INITIAL)
        await session.commit()
    try:
        yield owner
    finally:
        async with engine.begin() as connection:
            await connection.execute(delete(User).where(User.id == owner))


async def test_concurrent_profile_updates_preserve_both_settings_and_monotonic_versions(
    engine: AsyncEngine,
    committed_owner: UUID,
) -> None:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    ready = asyncio.Barrier(2)

    async def patch(body: ProfilePatch) -> None:
        async with factory() as session:
            cached = await session.get(UserProfile, committed_owner)
            await session.commit()
            await ready.wait()
            await ProfileService(session, CLOCK).patch_document(
                committed_owner,
                body,
                AsyncMock(),
                ScheduleService(session, CLOCK).profile_changed,
            )
            assert cached is not None

    async with asyncio.timeout(15):
        await asyncio.gather(
            patch(ProfilePatch(short_break_duration_min=20)),
            patch(ProfilePatch(intensity_gap_min=5)),
        )
    async with factory() as session:
        profile = await session.get(UserProfile, committed_owner)
        assert profile.short_break_duration_min == 20 and profile.intensity_gap_min == 5
        rows = list(
            await session.scalars(
                select(Schedule)
                .where(
                    Schedule.user_id == committed_owner,
                    Schedule.date == DAY,
                )
                .order_by(Schedule.version)
            )
        )
        assert [(row.version, row.is_active) for row in rows] == [(1, False), (2, False), (3, True)]


async def test_concurrent_task_creation_uses_committed_profile_settings(
    engine: AsyncEngine,
    committed_owner: UUID,
) -> None:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    ready = asyncio.Barrier(2)
    future = DAY + timedelta(days=1)

    async def patch() -> None:
        async with factory() as session:
            await ready.wait()
            await ProfileService(session, CLOCK).patch_document(
                committed_owner,
                ProfilePatch(work_end=time(16)),
                AsyncMock(),
                ScheduleService(session, CLOCK).profile_changed,
            )

    async def create() -> UUID:
        async with factory() as session:
            await ready.wait()
            result = await TaskService(
                session, CLOCK, coordinator=ScheduleService(session, CLOCK)
            ).create(
                committed_owner,
                TaskCreate(
                    title="Concurrent task",
                    type="routine",
                    duration_min=30,
                    planned_date=future,
                ),
            )
            return result.id

    async with asyncio.timeout(15):
        _, task_id = await asyncio.gather(patch(), create())
    async with factory() as session:
        plan = await ScheduleReader(session).get(committed_owner, future)
        own = next(slot for slot in plan.slots if slot.task_id == task_id)
        assert own.end_at <= datetime.combine(future, time(16), UTC)
        row = await session.get(Task, task_id)
        assert row.planned_date == future and row.status == TaskStatus.SCHEDULED
