from dataclasses import replace
from datetime import date, datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.errors import AppError
from app.core.time import Clock, parse_timezone, to_utc
from app.modules.planner.constraints import ConstraintError
from app.modules.planner.contracts import Interval, PlanContext
from app.modules.planner.time_grid import PlannerTimeError, make_time_grid
from app.modules.schedule.adapters import profile_snapshot, saved_slots, task_snapshot
from app.modules.schedule.placement import (
    external_placement_refusal,
    placement_error,
    require_movable_interval,
    selected_placement_refusals,
)
from app.modules.schedule.service import ScheduleService
from app.modules.tasks.events import TaskChanged, TaskChangedHandler, TaskScheduleEdit, task_changed
from app.modules.tasks.models import Task, TaskStatus
from app.modules.tasks.placement_schemas import (
    TaskDateLockRequest,
    TaskMoveRequest,
    TaskPinRequest,
    TaskPlacementRequest,
    TaskStartNowRequest,
)
from app.modules.tasks.repository import TaskRepository
from app.modules.tasks.schemas import TaskResponse
from app.modules.tasks.service import TaskStatusConflictError
from app.modules.users.service import ProfileValidationError


def _move_error(reason_code: str, message: str) -> AppError:
    return AppError(409, "TASK_MOVE_NOT_ALLOWED", message, {"reason_code": reason_code})


class TaskPlacementService:
    def __init__(
        self,
        session: AsyncSession,
        clock: Clock,
        scheduler: ScheduleService,
        on_changed: TaskChangedHandler = task_changed,
    ) -> None:
        self.session = session
        self.clock = clock
        self.scheduler = scheduler
        self.repository = TaskRepository(session)
        self.on_changed = on_changed

    async def pin(self, user_id: UUID, task_id: UUID, body: TaskPinRequest) -> TaskResponse:
        async with (
            self.session.begin(),
            self.scheduler.task_mutation(
                user_id, task_id, body.version, body.schedule_versions
            ) as task,
        ):
            if task.status in {TaskStatus.DONE, TaskStatus.SKIPPED}:
                raise TaskStatusConflictError()
            slot = await self.scheduler.task_slot(task)
            if slot is None:
                raise AppError(
                    409,
                    "TASK_PIN_NOT_ALLOWED",
                    "Сначала разместите задачу в расписании.",
                    {"reason_code": "PLACEMENT_REQUIRED"},
                )
            if task.planned_date != body.planned_date or slot.start_at != body.start_at:
                raise AppError(
                    409,
                    "TASK_PIN_NOT_ALLOWED",
                    "Закрепить можно только текущее время задачи. Обновите расписание.",
                    {"reason_code": "PLACEMENT_MISMATCH"},
                )
            if task.is_pinned:
                return TaskResponse.model_validate(task)
            now = to_utc(self.clock.now())
            interval = Interval(slot.start_at, slot.end_at)
            require_movable_interval(interval, task.actual_start, now)
            await self._check_external_interval(user_id, task.planned_date, interval)
            task.is_pinned = True
            task.pinned_start = slot.start_at
            result, event = await self._save_change(
                user_id,
                task,
                frozenset({"is_pinned", "pinned_start"}),
                task.planned_date,
                now,
                schedule_edit="pin",
            )
        await self.on_changed(event)
        return result

    async def move(self, user_id: UUID, task_id: UUID, body: TaskMoveRequest) -> TaskResponse:
        async with (
            self.session.begin(),
            self.scheduler.task_mutation(
                user_id,
                task_id,
                body.version,
                body.schedule_versions,
                target_date=body.planned_date,
            ) as task,
        ):
            if task.status in {TaskStatus.DONE, TaskStatus.SKIPPED}:
                raise TaskStatusConflictError()
            now = to_utc(self.clock.now())
            slot = await self.scheduler.task_slot(task)
            if (
                slot is not None
                and task.planned_date == body.planned_date
                and (slot.start_at == body.start_at)
            ):
                await self._check_external_interval(
                    user_id, task.planned_date, Interval(slot.start_at, slot.end_at)
                )
                return TaskResponse.model_validate(task)
            previous = Interval(slot.start_at, slot.end_at) if slot is not None else None
            require_movable_interval(previous, task.actual_start, now)
            old_date = task.planned_date
            values = {
                "planned_date": body.planned_date,
                "pinned_start": body.start_at if task.is_pinned else None,
                "status": TaskStatus.SCHEDULED,
            }
            changed = frozenset(
                name for name, value in values.items() if getattr(task, name) != value
            ) | {"start_at"}
            for name, value in values.items():
                setattr(task, name, value)
            result, event = await self._save_change(
                user_id, task, changed, old_date, now, schedule_edit="move", start_at=body.start_at
            )
        await self.on_changed(event)
        return result

    async def unpin(
        self, user_id: UUID, task_id: UUID, version: int, schedule_version: int
    ) -> TaskResponse:
        async with (
            self.session.begin(),
            self.scheduler.task_mutation(user_id, task_id, version, schedule_version) as task,
        ):
            if not task.is_pinned and task.pinned_start is None:
                return TaskResponse.model_validate(task)
            changed = frozenset(
                name
                for name, value in (("is_pinned", False), ("pinned_start", None))
                if getattr(task, name) != value
            )
            task.is_pinned = False
            task.pinned_start = None
            result, event = await self._save_change(
                user_id,
                task,
                changed,
                task.planned_date,
                to_utc(self.clock.now()),
                schedule_edit="pin",
            )
        await self.on_changed(event)
        return result

    async def set_date_lock(
        self, user_id: UUID, task_id: UUID, body: TaskDateLockRequest
    ) -> TaskResponse:
        async with (
            self.session.begin(),
            self.scheduler.task_mutation(
                user_id, task_id, body.version, body.schedule_versions
            ) as task,
        ):
            if task.is_date_locked == body.is_date_locked:
                return TaskResponse.model_validate(task)
            task.is_date_locked = body.is_date_locked
            result, event = await self._save_change(
                user_id,
                task,
                frozenset({"is_date_locked"}),
                task.planned_date,
                to_utc(self.clock.now()),
            )
        await self.on_changed(event)
        return result

    async def start_now(
        self, user_id: UUID, task_id: UUID, body: TaskStartNowRequest
    ) -> TaskResponse:
        async with (
            self.session.begin(),
            self.scheduler.task_mutation(
                user_id, task_id, body.version, body.schedule_versions
            ) as task,
        ):
            if task.status in {TaskStatus.DONE, TaskStatus.SKIPPED}:
                raise TaskStatusConflictError()
            if task.actual_start is not None:
                return TaskResponse.model_validate(task)
            now = to_utc(self.clock.now())
            state = await self.scheduler.profiles.get_profile(user_id)
            profile = profile_snapshot(state)
            if task.planned_date != now.astimezone(parse_timezone(profile.timezone)).date():
                raise _move_error(
                    "TASK_DATE_MISMATCH",
                    "Сначала перенесите задачу на текущую дату в поясе профиля",
                )
            try:
                interval = Interval(now, now + timedelta(minutes=task.duration_min))
            except OverflowError as exc:
                raise _move_error(
                    "OUTSIDE_SELECTED_DATE", "Интервал выходит за выбранную дату"
                ) from exc
            placement = TaskPlacementRequest(
                planned_date=task.planned_date,
                start_at=now,
                version=body.version,
                schedule_versions=body.schedule_versions,
            )
            await self._validate(user_id, task, placement, interval, now, starting=True)
            changed = {"actual_start"}
            task.actual_start = now
            if task.is_pinned and task.pinned_start != now:
                task.pinned_start = now
                changed.add("pinned_start")
            result, event = await self._save_change(
                user_id,
                task,
                frozenset(changed),
                task.planned_date,
                now,
                started_interval=interval,
            )
        await self.on_changed(event)
        return result

    async def _save_change(
        self,
        user_id: UUID,
        task: Task,
        changed: frozenset[str],
        old_date: date,
        now: datetime,
        *,
        started_interval: Interval | None = None,
        schedule_edit: TaskScheduleEdit | None = None,
        start_at: datetime | None = None,
    ) -> tuple[TaskResponse, TaskChanged]:
        task.version += 1
        task.updated_at = now
        flag_modified(task, "updated_at")
        await self.repository.save(task)
        event = TaskChanged(
            user_id, task.id, "updated", changed, old_date, task.planned_date, task.version, now
        )
        try:
            await self.scheduler.task_changed(
                event,
                started_interval=started_interval,
                schedule_edit=schedule_edit,
                start_at=start_at,
            )
        except AppError as exc:
            if exc.body.code in {"CONFLICT", "TASK_PLACEMENT_NOT_ALLOWED"}:
                raise AppError(
                    409,
                    "TASK_MOVE_NOT_ALLOWED",
                    exc.body.message,
                    {"reason_code": "SCHEDULE_CONSTRAINT", **exc.body.details},
                ) from exc
            raise
        await self.session.refresh(task)
        return TaskResponse.model_validate(task), event

    async def _check_external_interval(self, user_id: UUID, day: date, interval: Interval) -> None:
        profile = profile_snapshot(await self.scheduler.profiles.get_profile(user_id))
        busy = await self.scheduler.external_busy_by_day(user_id, (day,), profile.timezone)
        conflict = external_placement_refusal(busy[day], profile.timezone, interval)
        if conflict is not None:
            raise placement_error(conflict, "TASK_MOVE_NOT_ALLOWED")

    async def _validate(
        self,
        user_id: UUID,
        task: Task,
        body: TaskPlacementRequest,
        interval: Interval,
        now: datetime,
        *,
        starting: bool = False,
    ) -> bool:
        """Check immutable snapshots before changing any task fields; True denotes a saved pin."""
        days = tuple(sorted({task.planned_date, body.planned_date}))
        active = await self.scheduler.repository.active(user_id, days)
        history = {
            slot.task_id
            for plan in active.values()
            for slot in plan.slots
            if slot.task_id is not None
        }
        rows = await self.scheduler.repository.tasks(user_id, days, history)
        by_id = {row.id: row for row in rows}
        source = saved_slots(active.get(task.planned_date), by_id)
        own = tuple(
            slot for slot in source if slot.task is not None and slot.task.task_id == task.id
        )
        same_pin = (
            task.is_pinned
            and task.planned_date == body.planned_date
            and task.pinned_start == body.start_at
        )
        if same_pin:
            if len(own) != 1 or not own[0].is_pinned or own[0].interval != interval:
                raise AppError(
                    409, "SCHEDULE_RESULT_INCOMPLETE", "Сохранённый результат расписания неполон"
                )
            if not starting:
                return True
        protected = task.actual_start is not None or any(
            slot.interval.start <= now < slot.interval.end for slot in own
        )
        if protected and not (
            starting
            and task.actual_start is None
            and all(slot.interval == interval for slot in own)
        ):
            raise _move_error("TASK_STARTED", "Начатый интервал задачи нельзя изменить")
        if any(slot.interval.end <= now for slot in own):
            raise _move_error(
                "TASK_ALREADY_RESERVED", "Исторический интервал задачи нельзя изменить"
            )
        previous = saved_slots(active.get(body.planned_date), by_id)
        target_history = {slot.task.task_id for slot in previous if slot.task is not None}
        target_rows = [
            row
            for row in rows
            if (row.planned_date == body.planned_date and row.deleted_at is None)
            or row.id in target_history
        ]
        if any(row.id != task.id and row.planned_date != body.planned_date for row in target_rows):
            raise _move_error(
                "TASK_DATE_MISMATCH", "Дата задачи не совпадает с сохранённым расписанием"
            )
        selected = replace(
            task_snapshot(task), planned_date=body.planned_date, is_pinned=False, pinned_start=None
        )
        tasks = (*(task_snapshot(row) for row in target_rows if row.id != task.id), selected)
        profile = profile_snapshot(await self.scheduler.profiles.get_profile(user_id))
        busy = await self.scheduler.external_busy_by_day(
            user_id, (body.planned_date,), profile.timezone
        )
        context = PlanContext(
            profile, body.planned_date, now, tasks, "replan", busy_intervals=busy[body.planned_date]
        )
        try:
            bounds = make_time_grid(context).day_bounds
            if not bounds.start <= interval.start < interval.end <= bounds.end:
                raise _move_error(
                    "OUTSIDE_SELECTED_DATE",
                    "Интервал выходит за выбранную дату в часовом поясе профиля",
                )
            refusals = selected_placement_refusals(context, selected, interval, previous)
        except ConstraintError as exc:
            raise _move_error(exc.code, str(exc)) from exc
        except PlannerTimeError as exc:
            raise ProfileValidationError(
                "planned_date", exc.code, "Проверьте рабочее время"
            ) from exc
        if refusals:
            refusal = next(
                (item for item in refusals if item.code == "INTERVAL_OCCUPIED"), refusals[0]
            )
            raise placement_error(refusal, "TASK_MOVE_NOT_ALLOWED")
        return False
