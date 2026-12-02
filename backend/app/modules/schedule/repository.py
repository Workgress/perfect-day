"""Owner-scoped persistence; callers own transactions and lock the user before mutation."""

from datetime import date
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import AppError
from app.modules.planner.contracts import PlanResult
from app.modules.schedule.adapters import restore_plan
from app.modules.schedule.models import OnboardingCompletion, Schedule
from app.modules.tasks.models import Task
from app.modules.users.repository import ProfileRepository


class ScheduleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def result(self, user_id: UUID, schedule_id: UUID) -> PlanResult | None:
        row = await self.session.scalar(
            select(Schedule)
            .where(Schedule.id == schedule_id, Schedule.user_id == user_id)
            .options(selectinload(Schedule.slots))
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        try:
            ids = tuple(UUID(value) for value in row.summary.get("future_schedule_ids", []))
            if len(ids) != len(set(ids)) or schedule_id in ids:
                raise ValueError("Invalid future schedule references")
        except (ValueError, TypeError, AttributeError) as exc:
            raise AppError(
                409, "SCHEDULE_RESULT_INCOMPLETE", "Сохранённый результат расписания неполон"
            ) from exc
        future: tuple[PlanResult, ...] = ()
        if ids:
            targets = await self.session.scalars(
                select(Schedule)
                .where(Schedule.id.in_(ids), Schedule.user_id == user_id)
                .options(selectinload(Schedule.slots))
                .execution_options(populate_existing=True)
            )
            by_id = {target.id: target for target in targets}
            if len(by_id) != len(ids):
                raise AppError(
                    409, "SCHEDULE_RESULT_INCOMPLETE", "Сохранённый результат расписания неполон"
                )
            future = tuple(restore_plan(by_id[value]) for value in ids)
        return restore_plan(row, future)

    async def lock_user(self, user_id: UUID) -> bool:
        # A parent row also serializes first schedules (there may be no schedule to lock).
        # One owner lock covers source + transfer targets without cross-date deadlocks.
        return await ProfileRepository(self.session).get_user(user_id, for_update=True) is not None

    async def receipt(self, user_id: UUID, key: UUID) -> OnboardingCompletion | None:
        return await self.session.get(OnboardingCompletion, (user_id, key), populate_existing=True)

    async def active(self, user_id: UUID, days: tuple[date, ...]) -> dict[date, Schedule]:
        rows = await self.session.scalars(
            select(Schedule)
            .where(
                Schedule.user_id == user_id, Schedule.date.in_(days), Schedule.is_active.is_(True)
            )
            .options(selectinload(Schedule.slots))
            .order_by(Schedule.date)
            .execution_options(populate_existing=True)
        )
        return {row.date: row for row in rows}

    async def tasks(self, user_id: UUID, days: tuple[date, ...], history: set[UUID]) -> list[Task]:
        rows = await self.session.scalars(
            select(Task)
            .where(
                Task.user_id == user_id,
                or_(
                    (Task.planned_date.in_(days) & Task.deleted_at.is_(None)), Task.id.in_(history)
                ),
            )
            .order_by(Task.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return list(rows)

    async def active_versions(self, user_id: UUID, days: tuple[date, ...]) -> dict[date, int]:
        rows = await self.session.execute(
            select(Schedule.date, Schedule.version)
            .where(
                Schedule.user_id == user_id, Schedule.date.in_(days), Schedule.is_active.is_(True)
            )
            .order_by(Schedule.date)
        )
        return {day: version for day, version in rows}

    async def read_results(
        self, user_id: UUID, rows: tuple[Schedule, ...]
    ) -> dict[UUID, PlanResult]:
        references: dict[UUID, tuple[UUID, ...]] = {}
        try:
            for row in rows:
                if row.user_id != user_id:
                    raise ValueError("Schedule owner mismatch")
                values = row.summary.get("future_schedule_ids", [])
                if not isinstance(values, list):
                    raise ValueError("Invalid future schedule references")
                ids = tuple(UUID(value) for value in values)
                if len(ids) != len(set(ids)) or row.id in ids:
                    raise ValueError("Invalid future schedule references")
                references[row.id] = ids
        except (ValueError, TypeError, AttributeError) as exc:
            raise AppError(
                409, "SCHEDULE_RESULT_INCOMPLETE", "Сохранённый результат расписания неполон"
            ) from exc
        by_id = {row.id: row for row in rows}
        missing = {value for ids in references.values() for value in ids} - by_id.keys()
        if missing:
            targets = await self.session.scalars(
                select(Schedule)
                .where(Schedule.id.in_(missing), Schedule.user_id == user_id)
                .options(selectinload(Schedule.slots))
                .execution_options(populate_existing=True)
            )
            by_id.update((row.id, row) for row in targets)
        if missing - by_id.keys():
            raise AppError(
                409, "SCHEDULE_RESULT_INCOMPLETE", "Сохранённый результат расписания неполон"
            )
        return {
            row.id: restore_plan(
                row, tuple(restore_plan(by_id[value]) for value in references[row.id])
            )
            for row in rows
        }

    async def read_tasks(
        self, user_id: UUID, days: tuple[date, ...], references: set[UUID]
    ) -> list[Task]:
        rows = await self.session.scalars(
            select(Task)
            .where(
                Task.user_id == user_id,
                or_(
                    Task.planned_date.in_(days) & Task.deleted_at.is_(None),
                    Task.id.in_(references),
                ),
            )
            .order_by(Task.planned_date, Task.id)
            .execution_options(populate_existing=True)
        )
        return list(rows)

    async def next_version(self, user_id: UUID, day: date) -> int:
        maximum = await self.session.scalar(
            select(func.max(Schedule.version)).where(
                Schedule.user_id == user_id, Schedule.date == day
            )
        )
        return int(maximum or 0) + 1

    async def active_dates(self, user_id: UUID, since: date) -> tuple[date, ...]:
        rows = await self.session.scalars(
            select(Schedule.date)
            .where(
                Schedule.user_id == user_id, Schedule.is_active.is_(True), Schedule.date >= since
            )
            .order_by(Schedule.date)
        )
        return tuple(rows)

    async def active_timezones(
        self, user_id: UUID, since: date
    ) -> tuple[tuple[date, str | None], ...]:
        rows = await self.session.execute(
            select(Schedule.date, Schedule.summary["timezone"].as_string())
            .where(
                Schedule.user_id == user_id, Schedule.is_active.is_(True), Schedule.date >= since
            )
            .order_by(Schedule.date)
        )
        return tuple((day, timezone) for day, timezone in rows)
