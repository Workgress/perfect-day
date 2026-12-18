from dataclasses import asdict
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.modules.calendar_integrations.repository import CalendarRepository
from app.modules.imported_events.repository import ImportedEventRepository
from app.modules.planner.contracts import Interval, PlanResult, TaskRef
from app.modules.schedule.calendar_schemas import CalendarPeriodQuery
from app.modules.schedule.explanations import schedule_explanations
from app.modules.schedule.external import (
    DayEvent,
    external_events_by_day,
    imported_busy_by_day,
    read_external_events,
)
from app.modules.schedule.models import Schedule
from app.modules.schedule.planning_schemas import (
    ScheduleExplanations,
    SchedulePlanningDetails,
    TaskMoveRecommendation,
)
from app.modules.schedule.read_models import (
    SchedulePeriodReadDay,
    ScheduleReadMetrics,
    ScheduleReadMove,
    ScheduleReadResult,
    ScheduleReadSlot,
    ScheduleReadUnscheduled,
    ScheduleReadWarning,
)
from app.modules.schedule.repository import ScheduleRepository
from app.modules.tasks.schemas import TaskResponse


def _task_id(ref: TaskRef) -> UUID:
    if ref.task_id is None:
        raise AppError(
            409, "SCHEDULE_RESULT_INCOMPLETE", "Сохранённый результат расписания неполон"
        )
    return ref.task_id


class ScheduleReader:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = ScheduleRepository(session)
        self.calendars = CalendarRepository(session)
        self.imported_events = ImportedEventRepository(session)

    async def get_period_events(
        self, user_id: UUID, days: tuple[SchedulePeriodReadDay, ...], profile_timezone: str
    ) -> dict[date, tuple[DayEvent, ...]]:
        return await external_events_by_day(
            self.calendars,
            user_id,
            {day.date: day.schedule.timezone if day.schedule else profile_timezone for day in days},
        )

    async def get_period_busy(
        self, user_id: UUID, days: tuple[SchedulePeriodReadDay, ...], profile_timezone: str
    ) -> dict[date, tuple[Interval, ...]]:
        return await imported_busy_by_day(
            self.imported_events,
            user_id,
            {day.date: day.schedule.timezone if day.schedule else profile_timezone for day in days},
        )

    async def _with_external_events(
        self, user_id: UUID, result: ScheduleReadResult
    ) -> ScheduleReadResult:
        day = result.planned_date
        events = await external_events_by_day(self.calendars, user_id, {day: result.timezone})
        return result.model_copy(
            update={"external_events": read_external_events(events.get(day, ()), result)}
        )

    async def get_period(
        self, user_id: UUID, query: CalendarPeriodQuery
    ) -> tuple[SchedulePeriodReadDay, ...]:
        days = tuple(
            query.from_date + timedelta(days=index)
            for index in range((query.to_date - query.from_date).days + 1)
        )
        rows = await self.repository.active(user_id, days)
        plans = await self.repository.read_results(user_id, tuple(rows.values()))
        task_ids: dict[date, set[UUID]] = {}
        for day, row in rows.items():
            plan = plans[row.id]
            task_ids[day] = {
                *(slot.task_id for slot in row.slots if slot.task_id is not None),
                *(_task_id(item.task) for item in plan.unscheduled),
                *(_task_id(item.task) for item in plan.recommendations),
                *(_task_id(item.task) for item in plan.moves),
                *(_task_id(item.task) for item in plan.warnings if item.task is not None),
            }
        references = {value for values in task_ids.values() for value in values}
        tasks = await self.repository.read_tasks(user_id, days, references)
        if references - {task.id for task in tasks}:
            raise AppError(
                409, "SCHEDULE_RESULT_INCOMPLETE", "Сохранённый результат расписания неполон"
            )
        try:
            task_models = {task.id: TaskResponse.model_validate(task) for task in tasks}
            return tuple(
                SchedulePeriodReadDay(
                    date=day,
                    schedule=self._read_schedule(rows[day], plans[rows[day].id])
                    if day in rows
                    else None,
                    tasks=tuple(
                        task_models[task.id]
                        for task in tasks
                        if task.id in task_ids.get(day, set())
                        or (task.planned_date == day and task.deleted_at is None)
                    ),
                )
                for day in days
            )
        except ValueError as exc:
            raise AppError(
                409, "SCHEDULE_RESULT_INCOMPLETE", "Сохранённый результат расписания неполон"
            ) from exc

    async def get_details(self, user_id: UUID, day: date) -> SchedulePlanningDetails | None:
        row = (await self.repository.active(user_id, (day,))).get(day)
        if row is None:
            return None
        plan = await self.repository.result(user_id, row.id)
        if plan is None:
            return None
        try:
            explanations = schedule_explanations(plan)
            return SchedulePlanningDetails(
                schedule=await self._with_external_events(user_id, self._read_schedule(row, plan)),
                recommendations=tuple(
                    TaskMoveRecommendation(
                        task_id=_task_id(item.task),
                        from_date=item.from_date,
                        to_date=item.to_date,
                        reason_code=item.reason_code,
                        explanation=item.explanation,
                    )
                    for item in plan.recommendations
                ),
                **explanations.model_dump(),
            )
        except ValueError as exc:
            raise AppError(
                409, "SCHEDULE_RESULT_INCOMPLETE", "Сохранённый результат расписания неполон"
            ) from exc

    async def get_explanations(self, user_id: UUID, day: date) -> ScheduleExplanations | None:
        row = (await self.repository.active(user_id, (day,))).get(day)
        if row is None:
            return None
        plan = await self.repository.result(user_id, row.id)
        if plan is None:
            return None
        try:
            return schedule_explanations(plan)
        except ValueError as exc:
            raise AppError(
                409, "SCHEDULE_RESULT_INCOMPLETE", "Сохранённые пояснения расписания неполны"
            ) from exc

    async def get_recommendations(
        self, user_id: UUID, day: date
    ) -> tuple[TaskMoveRecommendation, ...] | None:
        row = (await self.repository.active(user_id, (day,))).get(day)
        if row is None:
            return None
        plan = await self.repository.result(user_id, row.id)
        if plan is None:
            return None
        return tuple(
            TaskMoveRecommendation(
                task_id=_task_id(item.task),
                from_date=item.from_date,
                to_date=item.to_date,
                reason_code=item.reason_code,
                explanation=item.explanation,
            )
            for item in plan.recommendations
        )

    async def get(self, user_id: UUID, day: date) -> ScheduleReadResult | None:
        row = (await self.repository.active(user_id, (day,))).get(day)
        if row is None:
            return None
        plan = await self.repository.result(user_id, row.id)
        if plan is None:
            return None
        return await self._with_external_events(user_id, self._read_schedule(row, plan))

    def _read_schedule(self, row: Schedule, plan: PlanResult) -> ScheduleReadResult:
        completed = {
            (slot.task.task_id, slot.interval.start, slot.interval.end)
            for slot in plan.slots
            if slot.task is not None and slot.preservation == "done"
        }
        return ScheduleReadResult(
            id=row.id,
            planned_date=plan.day,
            timezone=plan.timezone,
            version=row.version,
            algorithm_version=plan.algorithm_version,
            generated_at=row.generated_at,
            slots=tuple(
                ScheduleReadSlot(
                    id=slot.id,
                    kind=slot.kind.value,
                    task_id=slot.task_id,
                    start_at=slot.start_at,
                    end_at=slot.end_at,
                    is_pinned=slot.is_pinned,
                    reason_codes=tuple(
                        dict.fromkeys(
                            [
                                *slot.reason_codes,
                                *(
                                    ["TASK_COMPLETED"]
                                    if (slot.task_id, slot.start_at, slot.end_at) in completed
                                    else []
                                ),
                            ]
                        )
                    ),
                    explanation=slot.explanation,
                )
                for slot in row.slots
            ),
            unscheduled=tuple(
                ScheduleReadUnscheduled(task_id=_task_id(item.task), reason_codes=item.reason_codes)
                for item in plan.unscheduled
            ),
            metrics=ScheduleReadMetrics(**asdict(plan.metrics)),
            warnings=tuple(
                ScheduleReadWarning(
                    code=item.code,
                    message=item.message,
                    level=item.level,
                    task_id=item.task.task_id if item.task is not None else None,
                    target_date=item.target_date,
                )
                for item in plan.warnings
            ),
            moves=tuple(
                ScheduleReadMove(
                    task_id=_task_id(item.task),
                    from_date=item.from_date,
                    to_date=item.to_date,
                    reason_code=item.reason_code,
                )
                for item in plan.moves
            ),
        )
