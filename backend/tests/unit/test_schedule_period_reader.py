from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.modules.planner.contracts import (
    Interval,
    PlanMetrics,
    PlanResult,
    PlanSlot,
    TaskRef,
)
from app.modules.schedule.adapters import slot_row, stored_summary
from app.modules.schedule.calendar_schemas import CalendarPeriodQuery
from app.modules.schedule.models import Schedule
from app.modules.schedule.reader import ScheduleReader
from app.modules.schedule.repository import ScheduleRepository
from app.modules.tasks.models import Task, TaskPriority, TaskStatus, TaskType

OWNER = UUID(int=1)
DAY = date(2026, 12, 2)
NOW = datetime(2026, 12, 2, tzinfo=UTC)


def saved(day: date = DAY, task_id: UUID | None = None) -> Schedule:
    slots = (
        (PlanSlot("task", Interval(NOW, NOW + timedelta(minutes=30)), TaskRef(task_id=task_id)),)
        if task_id is not None
        else ()
    )
    plan = PlanResult(
        day,
        "Asia/Yekaterinburg",
        "planner-1.1.0",
        slots,
        (),
        PlanMetrics(30 if slots else 0, 30 if slots else 0, 480, 0, 0, 1.0),
    )
    row = Schedule(
        id=UUID(int=day.toordinal()),
        user_id=OWNER,
        date=day,
        version=2,
        algorithm_version=plan.algorithm_version,
        generated_at=NOW,
        critical_level=0,
        load_factor=Decimal("1.000"),
        summary=stored_summary(plan),
    )
    row.slots = [slot_row(row, slot) for slot in slots]
    for index, slot in enumerate(row.slots, 1):
        slot.id = UUID(int=index)
    return row


def task(task_id: UUID, day: date = DAY, deleted: bool = False) -> Task:
    return Task(
        id=task_id,
        user_id=OWNER,
        title="Calendar task",
        description=None,
        type=TaskType.ROUTINE,
        priority=TaskPriority.MEDIUM,
        duration_min=30,
        planned_date=day,
        deadline=None,
        status=TaskStatus.SCHEDULED,
        completed_at=None,
        version=1,
        created_at=NOW,
        updated_at=NOW,
        preferred_start=None,
        is_pinned=False,
        pinned_start=None,
        is_date_locked=False,
        actual_start=None,
        deleted_at=NOW if deleted else None,
    )


def query(length: int) -> CalendarPeriodQuery:
    return CalendarPeriodQuery.model_validate({"from": DAY, "to": DAY + timedelta(days=length - 1)})


@pytest.mark.parametrize("length", [1, 7, 42])
async def test_period_batches_queries_and_returns_all_missing_dates(length: int) -> None:
    session = AsyncMock(spec=AsyncSession)
    session.scalars.side_effect = [[], []]
    result = await ScheduleReader(session).get_period(OWNER, query(length))
    assert [day.date for day in result] == [DAY + timedelta(days=i) for i in range(length)]
    assert all(day.schedule is None and not day.tasks for day in result)
    assert session.scalars.await_count == 2
    session.commit.assert_not_awaited()
    session.flush.assert_not_awaited()
    session.execute.assert_not_awaited()


async def test_period_keeps_saved_empty_day_and_unscheduled_tasks_without_a_plan() -> None:
    session = AsyncMock(spec=AsyncSession)
    pending = task(UUID(int=20), DAY + timedelta(days=1))
    session.scalars.side_effect = [[saved()], [pending]]
    result = await ScheduleReader(session).get_period(OWNER, query(2))
    assert result[0].schedule is not None and result[0].schedule.slots == ()
    assert result[1].schedule is None
    assert [item.id for item in result[1].tasks] == [pending.id]


@pytest.mark.parametrize("deleted", [False, True])
async def test_period_preserves_task_details_referenced_by_historical_slots(deleted: bool) -> None:
    session = AsyncMock(spec=AsyncSession)
    moved = task(UUID(int=20), DAY + timedelta(days=60), deleted=deleted)
    session.scalars.side_effect = [[saved(task_id=moved.id)], [moved]]
    result = await ScheduleReader(session).get_period(OWNER, query(42))
    assert result[0].schedule is not None
    assert result[0].schedule.slots[0].task_id == moved.id
    assert result[0].tasks[0].id == moved.id
    assert all(not day.tasks for day in result[1:])
    assert session.scalars.await_count == 2


async def test_period_rejects_missing_or_foreign_task_reference() -> None:
    session = AsyncMock(spec=AsyncSession)
    session.scalars.side_effect = [[saved(task_id=UUID(int=20))], []]
    with pytest.raises(AppError) as error:
        await ScheduleReader(session).get_period(OWNER, query(1))
    assert error.value.body.code == "SCHEDULE_RESULT_INCOMPLETE"


@pytest.mark.parametrize("reference", ["invalid", None, {}, [str(UUID(int=2))] * 2])
async def test_batch_restore_rejects_corrupt_future_references(reference: object) -> None:
    row = saved()
    row.summary = {**row.summary, "future_schedule_ids": reference}
    with pytest.raises(AppError) as error:
        await ScheduleRepository(AsyncMock(spec=AsyncSession)).read_results(OWNER, (row,))
    assert error.value.body.code == "SCHEDULE_RESULT_INCOMPLETE"


async def test_batch_restore_loads_shared_future_version_once() -> None:
    source = saved()
    another = saved(DAY + timedelta(days=1))
    target = saved(DAY + timedelta(days=2))
    for row in (source, another):
        row.summary = {**row.summary, "future_schedule_ids": [str(target.id)]}
        row.summary["moves"] = [
            {
                "task_id": str(UUID(int=20)),
                "from_date": row.date.isoformat(),
                "to_date": target.date.isoformat(),
                "reason_code": "MOVED_FROM_CRITICAL_DAY",
            }
        ]
    session = AsyncMock(spec=AsyncSession)
    session.scalars.return_value = [target]
    result = await ScheduleRepository(session).read_results(OWNER, (source, another))
    assert set(result) == {source.id, another.id}
    assert result[source.id].future_plans[0].day == target.date
    session.scalars.assert_awaited_once()


async def test_batch_restore_reuses_target_already_loaded_within_period() -> None:
    source, target = saved(), saved(DAY + timedelta(days=1))
    source.summary = {**source.summary, "future_schedule_ids": [str(target.id)]}
    source.summary["moves"] = [
        {
            "task_id": str(UUID(int=20)),
            "from_date": source.date.isoformat(),
            "to_date": target.date.isoformat(),
            "reason_code": "MOVED_FROM_CRITICAL_DAY",
        }
    ]
    session = AsyncMock(spec=AsyncSession)
    result = await ScheduleRepository(session).read_results(OWNER, (source, target))
    assert result[source.id].future_plans[0].day == target.date
    session.scalars.assert_not_awaited()


async def test_batch_restore_rejects_missing_future_version_or_wrong_owner() -> None:
    source = saved()
    source.summary = {**source.summary, "future_schedule_ids": [str(UUID(int=99))]}
    session = AsyncMock(spec=AsyncSession)
    session.scalars.return_value = []
    repository = ScheduleRepository(session)
    with pytest.raises(AppError):
        await repository.read_results(OWNER, (source,))
    with pytest.raises(AppError):
        await repository.read_results(UUID(int=2), (source,))


async def test_period_sql_scopes_owner_and_does_not_lock_tasks() -> None:
    session = AsyncMock(spec=AsyncSession)
    session.scalars.side_effect = [[], []]
    await ScheduleReader(session).get_period(OWNER, query(42))
    for call in session.scalars.await_args_list:
        statement = call.args[0]
        compiled = statement.compile(dialect=postgresql.dialect())
        assert OWNER in compiled.params.values()
        assert "FOR UPDATE" not in str(compiled)
    sql = str(session.scalars.await_args_list[0].args[0])
    assert "schedules.is_active IS true" in sql
