"""Transactional integration for the planner; ordinary task CRUD stays with its owner."""

import logging
from collections import Counter
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.time import Clock, LocalTimeError, parse_timezone, to_utc
from app.modules.calendar_integrations.repository import CalendarRepository
from app.modules.imported_events.repository import ImportedEventRepository
from app.modules.planner.constraints import ConstraintError
from app.modules.planner.contracts import (
    FutureDay,
    Interval,
    PlacementChange,
    PlanContext,
    PlanMode,
    PlanProfile,
    PlanResult,
    PlanSlot,
    PlanTask,
    ReplanResult,
    ScheduleBuilder,
    TaskRef,
)
from app.modules.planner.engine import build_schedule
from app.modules.planner.replan import (
    adapt_previous_timezone,
    preserve_reservations,
    replan_remaining_day,
)
from app.modules.planner.time_grid import PlannerTimeError, make_time_grid
from app.modules.schedule.adapters import (
    profile_snapshot,
    quantized_plan,
    quantized_slot,
    recover_saved_slots,
    saved_slots,
    slot_row,
    stored_summary,
    task_snapshot,
    with_started_interval,
)
from app.modules.schedule.external import busy_intervals, external_events_by_day
from app.modules.schedule.local_plan import plan_local_day, with_pin_state
from app.modules.schedule.models import (
    OnboardingCompletion,
    Schedule,
    ScheduleSlot,
    ScheduleTrigger,
    TaskReplanReceipt,
)
from app.modules.schedule.placement import check_selected_placement, require_movable_interval
from app.modules.schedule.planning_schemas import (
    PlacementCheckRequest,
    PlacementCheckResponse,
    PlacementRefusal,
)
from app.modules.schedule.profile_policy import SCHEDULE_PROFILE_FIELDS, profile_replan_days
from app.modules.schedule.repository import ScheduleRepository
from app.modules.schedule.schemas import OnboardingRequest, PlanPreview, PreviewSlot
from app.modules.schedule.task_policy import task_replan_scope
from app.modules.tasks.errors import TaskNotFoundError
from app.modules.tasks.events import TaskChanged, TaskScheduleEdit
from app.modules.tasks.models import Task, TaskStatus
from app.modules.tasks.repository import TaskRepository
from app.modules.tasks.versioning import check_task_version
from app.modules.users.events import ProfileChanged
from app.modules.users.models import UserProfile
from app.modules.users.schemas import ProfileDocument
from app.modules.users.service import (
    ProfileService,
    ProfileUserNotFoundError,
    ProfileValidationError,
)

logger = logging.getLogger(__name__)


def _error(code: str, message: str) -> AppError:
    return AppError(409, code, message)


class ScheduleService:
    def __init__(
        self, session: AsyncSession, clock: Clock, *, builder: ScheduleBuilder = build_schedule
    ) -> None:
        self.session = session
        self.clock = clock
        self.repository = ScheduleRepository(session)
        self.calendars = CalendarRepository(session)
        self.imported_events = ImportedEventRepository(session)
        self.profiles = ProfileService(session, clock)
        self.builder = builder

    async def external_busy_by_day(
        self, user_id: UUID, days: tuple[date, ...], timezone: str
    ) -> dict[date, tuple[Interval, ...]]:
        try:
            imported = await self.imported_events.busy_by_day(user_id, days, timezone)
            events = await external_events_by_day(
                self.calendars, user_id, dict.fromkeys(days, timezone)
            )
            return {day: (*imported[day], *busy_intervals(events.get(day, ()))) for day in days}
        except (LocalTimeError, OverflowError) as exc:
            code = exc.code if isinstance(exc, LocalTimeError) else "DATE_RANGE_UNSUPPORTED"
            raise ProfileValidationError(
                "planned_date", code, "Выбранная дата недоступна в часовом поясе профиля"
            ) from exc

    async def lock_user(self, user_id: UUID) -> None:
        if not await self.repository.lock_user(user_id):
            raise ProfileUserNotFoundError()

    @asynccontextmanager
    async def mutation(self, user_id: UUID) -> AsyncIterator[None]:
        """CRUD integration: lock BEFORE task writes; mutate + replan inside this savepoint.

        The caller owns the outer transaction/commit. Exceptions roll back the task mutation
        and schedules together. Never acquire task locks before this owner lock.

        Within the caller's session.begin():
            async with scheduler.mutation(user_id):
                # Perform the task owner's CRUD operation and flush it here.
                await scheduler.replan(user_id, day, ScheduleTrigger.TASK_UPDATED)
        """
        async with self.session.begin_nested():
            await self.lock_user(user_id)
            yield

    async def _check_schedule_versions(
        self, user_id: UUID, expected_versions: Mapping[date, int]
    ) -> None:
        """Compare versions while the caller holds the owner lock, before any writes."""
        days = tuple(sorted(expected_versions))
        current = await self.repository.active_versions(user_id, days)
        for day in days:
            expected_version = expected_versions[day]
            current_version = current.get(day, 0)
            if expected_version != current_version:
                raise AppError(
                    409,
                    "SCHEDULE_VERSION_CONFLICT",
                    "Расписание уже изменено, обновите данные",
                    {
                        "planned_date": day.isoformat(),
                        "expected_version": expected_version,
                        "current_version": current_version,
                    },
                )

    @asynccontextmanager
    async def task_mutation(
        self,
        user_id: UUID,
        task_id: UUID,
        version: int,
        schedule_versions: Mapping[date, int] | int,
        *,
        target_date: date | None = None,
    ) -> AsyncIterator[Task]:
        """Caller owns the transaction; a single version refers to the locked task's day."""
        async with self.mutation(user_id):
            task = await TaskRepository(self.session).get(user_id, task_id, for_update=True)
            if task is None:
                raise TaskNotFoundError()
            check_task_version(task, version)
            expected_versions = (
                {task.planned_date: schedule_versions}
                if isinstance(schedule_versions, int)
                else schedule_versions
            )
            required = {task.planned_date, target_date or task.planned_date}
            if set(expected_versions) != required:
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    "Ошибка проверки данных",
                    {
                        "fields": [
                            {
                                "field": "body.schedule_versions",
                                "code": "SCHEDULE_DATES_MISMATCH",
                                "message": "Нужны версии только исходного и целевого дней задачи",
                            }
                        ]
                    },
                )
            await self._check_schedule_versions(user_id, expected_versions)
            state = await self.profiles.get_profile(user_id)
            if state is None or state.onboarding_completed_at is None:
                raise _error("ONBOARDING_REQUIRED", "Завершите настройку профиля")
            profile_snapshot(state)
            yield task

    def _calculate(self, context: PlanContext) -> PlanResult:
        try:
            result = self.builder(context)
            represented = [slot.task for slot in result.slots if slot.task is not None]
            represented.extend(item.task for item in result.unscheduled)
            if (
                Counter(represented) != Counter(task.ref for task in context.tasks)
                or result.day != context.day
                or result.timezone != context.profile.timezone
                or result.moves
                or result.future_plans
            ):
                raise ValueError("Planner returned an incomplete or unrelated draft result")
            return result
        except PlannerTimeError as exc:
            raise ProfileValidationError(
                "planned_date", exc.code, "Рабочее время недоступно в выбранную дату"
            ) from exc
        except ConstraintError as exc:
            raise _error("CONFLICT", "Изменение нарушает сохранённые интервалы расписания") from exc
        except Exception as exc:
            logger.exception("Planner calculation failed")
            raise AppError(503, "PLANNER_UNAVAILABLE", "Планировщик временно недоступен") from exc

    async def _draft_profile(
        self, user_id: UUID, body: OnboardingRequest
    ) -> tuple[PlanProfile, datetime]:
        profile = profile_snapshot(await self.profiles.get_profile(user_id))
        now = to_utc(self.clock.now())
        today = now.astimezone(parse_timezone(profile.timezone)).date()
        if body.planned_date != today:
            raise AppError(
                409,
                "PLANNED_DATE_CHANGED",
                "Текущая дата изменилась",
                {
                    "planned_date": today.isoformat(),
                    "timezone": profile.timezone,
                },
            )
        return profile, now

    async def _draft_context(
        self, user_id: UUID, body: OnboardingRequest, mode: PlanMode
    ) -> PlanContext:
        profile, now = await self._draft_profile(user_id, body)
        today = body.planned_date
        tasks = tuple(
            PlanTask(TaskRef(task_index=index), task.type.value, task.duration_min, today)
            for index, task in enumerate(body.tasks)
        )
        busy = await self.external_busy_by_day(user_id, (today,), profile.timezone)
        context = PlanContext(profile, today, now, tasks, mode, busy_intervals=busy[today])
        try:
            grid = make_time_grid(context)
        except PlannerTimeError as exc:
            raise ProfileValidationError(
                "planned_date", exc.code, "Проверьте рабочее время выбранной даты"
            ) from exc
        window = (grid.work_window.end - grid.work_window.start) // timedelta(minutes=1)
        if sum(task.duration_min for task in tasks) > window:
            raise ProfileValidationError(
                "tasks", "WORK_WINDOW_EXCEEDED", "Общая длительность превышает рабочее окно"
            )
        return context

    async def preview(self, user_id: UUID, body: OnboardingRequest) -> PlanPreview:
        context = await self._draft_context(user_id, body, "preview")
        plan = self._calculate(context)
        tz = parse_timezone(context.profile.timezone)
        slots = []
        for item in plan.slots:
            if item.task is None:
                continue
            assert item.task.task_index is not None and item.explanation
            slots.append(
                PreviewSlot(
                    task_index=item.task.task_index,
                    start_time=item.interval.start.astimezone(tz).time().replace(tzinfo=None),
                    end_time=item.interval.end.astimezone(tz).time().replace(tzinfo=None),
                    explanation=item.explanation,
                )
            )
        return PlanPreview(
            planned_date=context.day,
            timezone=context.profile.timezone,
            slots=slots,
            unscheduled_task_indexes=sorted(
                item.task.task_index
                for item in plan.unscheduled
                if item.task.task_index is not None
            ),
        )

    async def complete(self, user_id: UUID, key: UUID, body: OnboardingRequest) -> ProfileDocument:
        """Caller owns the outer transaction; even caught errors leave no partial operation."""
        async with self.mutation(user_id):
            original = body.model_dump(mode="json")
            receipt = await self.repository.receipt(user_id, key)
            if receipt is not None:
                if receipt.request_body != original:
                    raise _error("IDEMPOTENCY_CONFLICT", "Ключ уже использован с другим содержимым")
                return ProfileDocument.model_validate(receipt.response_body)
            state = await self.profiles.get_profile(user_id)
            if state is not None and state.onboarding_completed_at is not None:
                raise _error("ONBOARDING_ALREADY_COMPLETED", "Настройка уже завершена")
            if body.tasks:
                completed_at = await self._create_initial_plan(user_id, body)
            else:
                _, completed_at = await self._draft_profile(user_id, body)
            profile = await self.session.get(UserProfile, user_id)
            assert profile is not None
            profile.onboarding_completed_at = completed_at
            await self.session.flush()
            document = await self.profiles.get_document(user_id)
            self.session.add(
                OnboardingCompletion(
                    user_id=user_id,
                    key=key,
                    request_body=original,
                    response_body=document.model_dump(mode="json"),
                )
            )
            await self.session.flush()
            return document

    async def _create_initial_plan(self, user_id: UUID, body: OnboardingRequest) -> datetime:
        context = await self._draft_context(user_id, body, "initial")
        if await self.repository.tasks(
            user_id, (context.day,), set()
        ) or await self.repository.active(user_id, (context.day,)):
            raise _error("CONFLICT", "На эту дату уже есть задачи или расписание")
        plan = self._calculate(context)
        if plan.unscheduled:
            raise _error("PLAN_CAPACITY_EXCEEDED", "Все задачи не помещаются в расписание")
        # Initial index ties must retain the same order after conversion to persisted UUIDs.
        ids = sorted((uuid4() for _ in body.tasks), key=lambda value: value.int)
        refs = {index: TaskRef(task_id=task_id) for index, task_id in enumerate(ids)}
        for index, draft in enumerate(body.tasks):
            self.session.add(
                Task(
                    id=refs[index].task_id,
                    user_id=user_id,
                    title=draft.title.strip(),
                    type=draft.type,
                    duration_min=draft.duration_min,
                    planned_date=context.day,
                    status=TaskStatus.SCHEDULED,
                    created_at=context.now,
                )
            )
        await self.session.flush()
        plan = replace(
            plan,
            slots=tuple(
                replace(item, task=refs[item.task.task_index])
                if item.task is not None and item.task.task_index is not None
                else item
                for item in plan.slots
            ),
            status_changes=(),
        )
        await self._save_plan(user_id, quantized_plan(plan), ScheduleTrigger.INITIAL)
        return context.now

    async def _save_plan(
        self, user_id: UUID, plan: PlanResult, trigger: ScheduleTrigger
    ) -> Schedule:
        version = await self.repository.next_version(user_id, plan.day)
        old = (await self.repository.active(user_id, (plan.day,))).get(plan.day)
        if old is not None:
            old.is_active = False
            await self.session.flush()
        row = Schedule(
            user_id=user_id,
            date=plan.day,
            version=version,
            is_active=True,
            algorithm_version=plan.algorithm_version,
            critical_level=plan.metrics.critical_level,
            load_factor=Decimal(str(plan.metrics.load_factor)),
            trigger=trigger,
            summary=stored_summary(plan),
        )
        self.session.add(row)
        await self.session.flush()
        self.session.add_all(slot_row(row, item) for item in plan.slots)
        await self.session.flush()
        return row

    async def check_placement(
        self, user_id: UUID, body: PlacementCheckRequest
    ) -> PlacementCheckResponse:
        await self.lock_user(user_id)
        task = await TaskRepository(self.session).get(user_id, body.task_id)
        if task is None:
            raise TaskNotFoundError()
        check_task_version(task, body.version)
        state = await self.profiles.get_profile(user_id)
        if state is None or state.onboarding_completed_at is None:
            raise _error("ONBOARDING_REQUIRED", "Завершите настройку профиля")
        profile = profile_snapshot(state)
        interval = Interval(body.start_at, body.end_at)
        reasons: tuple[PlacementRefusal, ...]
        if task.planned_date != body.planned_date:
            reasons = (
                PlacementRefusal(
                    code="TASK_DATE_MISMATCH",
                    message="Выбранная дата отличается от даты задачи. Сначала перенесите задачу.",
                ),
            )
        else:
            active = await self.repository.active(user_id, (body.planned_date,))
            schedule = active.get(body.planned_date)
            history = (
                {slot.task_id for slot in schedule.slots if slot.task_id is not None}
                if schedule
                else set()
            )
            rows = await self.repository.tasks(user_id, (body.planned_date,), history)
            previous = saved_slots(schedule, {row.id: row for row in rows})
            if any(row.planned_date != body.planned_date for row in rows):
                raise _error("CONFLICT", "Дата задачи не совпадает с сохранённым расписанием")
            busy = await self.external_busy_by_day(user_id, (body.planned_date,), profile.timezone)
            context = PlanContext(
                profile,
                body.planned_date,
                to_utc(self.clock.now()),
                tuple(task_snapshot(row) for row in rows),
                "replan",
                busy_intervals=busy[body.planned_date],
            )
            try:
                bounds = make_time_grid(context).day_bounds
                if not bounds.start <= interval.start < interval.end <= bounds.end:
                    reasons = (
                        PlacementRefusal(
                            code="OUTSIDE_SELECTED_DATE",
                            message="Интервал выходит за выбранную дату в часовом поясе профиля.",
                        ),
                    )
                else:
                    reasons = check_selected_placement(
                        context, task_snapshot(task), interval, previous
                    )
            except ConstraintError as exc:
                raise AppError(
                    409, "CONFLICT", str(exc), details={"reason_code": exc.code}
                ) from exc
            except PlannerTimeError as exc:
                raise ProfileValidationError(
                    "planned_date", exc.code, "Проверьте рабочее время"
                ) from exc
        return PlacementCheckResponse(**body.model_dump(), allowed=not reasons, reasons=reasons)

    async def replan(
        self,
        user_id: UUID,
        day: date,
        trigger: ScheduleTrigger,
        *,
        allow_date_change: bool = False,
        expected_version: int | None = None,
        started_interval: tuple[UUID, Interval] | None = None,
        reference_time: datetime | None = None,
        recover_orphaned_history: bool = False,
    ) -> ReplanResult:
        async with self.mutation(user_id):
            state = await self.profiles.get_profile(user_id)
            if state is None or state.onboarding_completed_at is None:
                raise _error("ONBOARDING_REQUIRED", "Завершите настройку профиля")
            profile = profile_snapshot(state)
            if expected_version is not None:
                await self._check_schedule_versions(user_id, {day: expected_version})
            now = (
                started_interval[1].start
                if started_interval is not None
                else to_utc(reference_time if reference_time is not None else self.clock.now())
            )
            days = tuple(day + timedelta(days=i) for i in range(min(7, (date.max - day).days) + 1))
            active = await self.repository.active(user_id, days)
            history = {
                slot.task_id
                for row in active.values()
                for slot in row.slots
                if slot.task_id is not None
            }
            rows = await self.repository.tasks(user_id, days, history)
            busy = await self.external_busy_by_day(user_id, days, profile.timezone)
            by_id = {row.id: row for row in rows}
            snapshots = {}
            for selected in days:
                saved = active.get(selected)
                recovered: tuple[PlanSlot, ...] = ()
                if recover_orphaned_history and saved is not None:
                    previous, recovered = recover_saved_slots(saved, by_id)
                else:
                    previous = saved_slots(saved, by_id)
                historical = {
                    slot.task.task_id
                    for slot in previous
                    if slot.task is not None
                    and (
                        slot.interval.start <= now
                        or by_id[cast(UUID, slot.task.task_id)].status == TaskStatus.DONE
                        or by_id[cast(UUID, slot.task.task_id)].actual_start is not None
                    )
                }
                tasks = tuple(
                    task_snapshot(row)
                    for row in rows
                    if (row.planned_date == selected and row.deleted_at is None)
                    or row.id in historical
                )
                if any(task.planned_date != selected for task in tasks):
                    raise _error("CONFLICT", "Дата исторической задачи не совпадает с расписанием")
                snapshots[selected] = (
                    PlanContext(
                        profile,
                        selected,
                        now,
                        tasks,
                        "replan",
                        allow_date_change=allow_date_change,
                        fixed_slots=recovered,
                        busy_intervals=busy[selected],
                    ),
                    previous,
                )
            source, previous = snapshots[day]
            try:
                if started_interval is not None:
                    task_id, interval = started_interval
                    row = by_id.get(task_id)
                    if row is None or row.planned_date != day or row.deleted_at is not None:
                        raise ConstraintError("TASK_CONTEXT_MISMATCH", "Задача не принадлежит дню")
                    previous = with_started_interval(previous, task_snapshot(row), interval)
                future = tuple(
                    FutureDay(
                        selected,
                        ctx.tasks,
                        preserve_reservations(
                            ctx,
                            adapt_previous_timezone(
                                ctx,
                                saved,
                                active[selected].summary.get("timezone")
                                if trigger == ScheduleTrigger.PROFILE_CHANGED and selected in active
                                else None,
                            ),
                        ),
                        busy_intervals=ctx.busy_intervals,
                    )
                    for selected, (ctx, saved) in snapshots.items()
                    if selected != day
                )
                source = replace(source, future_days=future)
                calculated = replan_remaining_day(
                    source,
                    previous,
                    previous_timezone=active[day].summary.get("timezone")
                    if trigger == ScheduleTrigger.PROFILE_CHANGED and day in active
                    else None,
                )
            except ConstraintError as exc:
                if trigger == ScheduleTrigger.PROFILE_CHANGED:
                    conflict_task = (
                        by_id.get(exc.task.task_id)
                        if exc.task is not None and exc.task.task_id is not None
                        else None
                    )
                    conflict_day = conflict_task.planned_date if conflict_task is not None else day
                    conflict_schedule = active.get(conflict_day)
                    raise AppError(
                        409,
                        "PROFILE_SCHEDULE_CONFLICT",
                        "Новый режим несовместим с закреплением или сохранённой историей",
                        {
                            "reason_code": exc.code,
                            "planned_date": conflict_day.isoformat(),
                            "task_id": str(exc.task.task_id) if exc.task is not None else None,
                            "timezone": profile.timezone,
                            "schedule_timezone": conflict_schedule.summary.get("timezone")
                            if conflict_schedule is not None
                            else None,
                        },
                    ) from exc
                raise AppError(
                    409,
                    "CONFLICT",
                    str(exc),
                    details={
                        "reason_code": exc.code,
                        "task_id": str(exc.task.task_id) if exc.task is not None else None,
                    },
                ) from exc
            except PlannerTimeError as exc:
                raise ProfileValidationError(
                    "planned_date", exc.code, "Проверьте рабочее время"
                ) from exc
            except Exception as exc:
                logger.exception("Planner replanning failed")
                raise AppError(
                    503, "PLANNER_UNAVAILABLE", "Планировщик временно недоступен"
                ) from exc
            plan = quantized_plan(calculated.plan)
            changes = []
            for item in calculated.changes:
                before = quantized_slot(item.before) if item.before is not None else None
                after = quantized_slot(item.after) if item.after is not None else None
                if (
                    before is not None
                    and after is not None
                    and replace(before, preservation=None) == replace(after, preservation=None)
                ):
                    continue
                changes.append(
                    PlacementChange(item.task, item.kind, before, after, item.reason_codes)
                )
            changed_tasks: set[UUID] = set()
            for move in plan.moves:
                assert move.task.task_id is not None
                row = by_id[move.task.task_id]
                row.moved_from_date = move.from_date
                row.planned_date = move.to_date
                changed_tasks.add(row.id)
            saved_versions = []
            for target in (plan, *plan.future_plans):
                for change in target.status_changes:
                    assert change.task.task_id is not None
                    row = by_id[change.task.task_id]
                    if row.deleted_at is None:
                        row.status = TaskStatus(change.next)
                        changed_tasks.add(row.id)
                saved_versions.append(await self._save_plan(user_id, target, trigger))
            saved_versions[0].summary = {
                **saved_versions[0].summary,
                "future_schedule_ids": [str(row.id) for row in saved_versions[1:]],
            }
            for task_id in changed_tasks:
                by_id[task_id].version += 1
            await self.session.flush()
            return ReplanResult(plan, tuple(changes))

    async def task_slot(self, task: Task) -> ScheduleSlot | None:
        active = (await self.repository.active(task.user_id, (task.planned_date,))).get(
            task.planned_date
        )
        slots = [slot for slot in (active.slots if active else ()) if slot.task_id == task.id]
        if not slots and not task.is_pinned:
            return None
        if len(slots) != 1 or (
            slots[0].is_pinned != task.is_pinned
            or (task.is_pinned and slots[0].start_at != task.pinned_start)
            or slots[0].end_at - slots[0].start_at != timedelta(minutes=task.duration_min)
        ):
            raise _error("SCHEDULE_RESULT_INCOMPLETE", "Сохранённый интервал задачи неполон")
        return slots[0]

    async def _write_local_day(
        self,
        event: TaskChanged,
        profile: PlanProfile,
        day: date,
        trigger: ScheduleTrigger,
        *,
        start_at: datetime | None,
        schedule_edit: TaskScheduleEdit | None = None,
    ) -> int:
        active = (await self.repository.active(event.user_id, (day,))).get(day)
        edited = await self.session.get(Task, event.task_id)
        assert edited is not None
        source_only = day != event.new_planned_date
        if schedule_edit == "date" and source_only:
            old = next(
                (
                    slot
                    for slot in (active.slots if active else ())
                    if slot.task_id == event.task_id
                ),
                None,
            )
            previous_interval = Interval(old.start_at, old.end_at) if old is not None else None
            require_movable_interval(previous_interval, edited.actual_start, event.occurred_at)
        if active is None and (source_only or schedule_edit == "pin"):
            return event.version
        # Older plans can have slots without a stored summary.
        saved = (
            await self.repository.result(event.user_id, active.id)
            if active is not None and active.summary
            else None
        )
        if saved is not None and saved.timezone != profile.timezone:
            raise _error(
                "SCHEDULE_TIMEZONE_CONFLICT",
                "Часовой пояс расписания отличается от пояса профиля. Обновите расписание.",
            )
        history = {
            slot.task_id for slot in (active.slots if active else ()) if slot.task_id is not None
        }
        rows = await self.repository.tasks(event.user_id, (day,), history)
        by_id = {row.id: row for row in rows}
        if not history <= by_id.keys() or any(
            row.planned_date != day and (row.id != event.task_id or not source_only) for row in rows
        ):
            raise _error("SCHEDULE_RESULT_INCOMPLETE", "Для сохранения плана не хватает данных")
        previous = saved.slots if saved else saved_slots(active, by_id)
        ref = TaskRef(task_id=event.task_id)
        if schedule_edit == "pin":
            if not any(slot.task == ref for slot in previous):
                return event.version
            previous = tuple(
                with_pin_state(slot, edited.is_pinned) if slot.task == ref else slot
                for slot in previous
            )
            if saved is not None and active is not None:
                updated = await self._save_plan(
                    event.user_id, replace(saved, slots=previous, status_changes=()), trigger
                )
                updated.summary = {
                    **updated.summary,
                    "future_schedule_ids": active.summary.get("future_schedule_ids", []),
                }
                return event.version
        elif schedule_edit is not None:
            previous = tuple(slot for slot in previous if slot.task != ref)

        snapshots = {row.id: task_snapshot(row) for row in rows if row.planned_date == day}
        selected = None
        if not source_only and (event.operation == "created" or schedule_edit == "move"):
            selected = replace(snapshots[event.task_id], is_pinned=False, pinned_start=None)
            snapshots[event.task_id] = selected
        busy = await self.external_busy_by_day(event.user_id, (day,), profile.timezone)
        context = PlanContext(
            profile,
            day,
            event.occurred_at,
            tuple(snapshots.values()),
            "replan",
            busy_intervals=busy.get(day, ()),
        )
        try:
            plan = plan_local_day(
                context,
                previous,
                task=selected,
                start_at=start_at if selected is not None else None,
                previous_unscheduled=saved.unscheduled if saved else (),
            )
            if selected is not None and edited.is_pinned:
                plan = replace(
                    plan,
                    slots=tuple(
                        with_pin_state(slot, True) if slot.task == ref else slot
                        for slot in plan.slots
                    ),
                )
        except AppError:
            raise
        except ConstraintError as exc:
            raise AppError(409, "CONFLICT", str(exc), {"reason_code": exc.code}) from exc
        except PlannerTimeError as exc:
            raise ProfileValidationError(
                "planned_date", exc.code, "Проверьте рабочее время"
            ) from exc
        except Exception as exc:
            logger.exception("Local schedule calculation failed")
            raise AppError(503, "PLANNER_UNAVAILABLE", "Планировщик временно недоступен") from exc
        await self._save_plan(event.user_id, quantized_plan(plan), trigger)
        if plan.status_changes:
            edited.status = TaskStatus.SCHEDULED
            edited.version += 1
        return edited.version

    async def task_changed(
        self,
        event: TaskChanged,
        *,
        started_interval: Interval | None = None,
        start_at: datetime | None = None,
        schedule_version: int | None = None,
        schedule_edit: TaskScheduleEdit | None = None,
    ) -> None:
        scope = task_replan_scope(event)
        if scope is None:
            return
        transaction = (
            self.session.begin_nested() if self.session.in_transaction() else self.session.begin()
        )
        async with transaction, self.mutation(event.user_id):
            key = (event.user_id, event.task_id, event.version)
            if await self.session.get(TaskReplanReceipt, key) is not None:
                return
            current = await self.session.scalar(
                select(Task.version).where(Task.id == event.task_id, Task.user_id == event.user_id)
            )
            if current != event.version:
                return
            state = await self.profiles.get_profile(event.user_id)
            version = event.version
            if event.operation == "created":
                if state is not None and state.onboarding_completed_at is not None:
                    day = scope.days[0]
                    if schedule_version is not None:
                        await self._check_schedule_versions(event.user_id, {day: schedule_version})
                    version = await self._write_local_day(
                        event, profile_snapshot(state), day, scope.trigger, start_at=start_at
                    )
                elif start_at is not None:
                    raise _error("ONBOARDING_REQUIRED", "Завершите настройку профиля")
            elif schedule_edit is not None:
                if state is not None and state.onboarding_completed_at is not None:
                    profile = profile_snapshot(state)
                    for day in scope.days:
                        version = await self._write_local_day(
                            event,
                            profile,
                            day,
                            scope.trigger,
                            start_at=start_at,
                            schedule_edit=schedule_edit,
                        )
            elif state is not None and state.onboarding_completed_at is not None:
                for day in scope.days:
                    if started_interval is None:
                        await self.replan(event.user_id, day, scope.trigger)
                    else:
                        await self.replan(
                            event.user_id,
                            day,
                            scope.trigger,
                            started_interval=(event.task_id, started_interval),
                        )
            self.session.add(
                TaskReplanReceipt(user_id=event.user_id, task_id=event.task_id, version=version)
            )
            await self.session.flush()

    async def profile_changed(self, event: ProfileChanged) -> None:
        if not event.changed_fields & SCHEDULE_PROFILE_FIELDS:
            return
        async with self.mutation(event.user_id):
            state = await self.profiles.get_profile(event.user_id)
            if state is None or state.onboarding_completed_at is None:
                return
            now = to_utc(event.occurred_at)
            since = now.date() - timedelta(days=min(2, (now.date() - date.min).days))
            saved = await self.repository.active_timezones(event.user_id, since)
            for selected in profile_replan_days(state.timezone, now, saved):
                await self.replan(
                    event.user_id,
                    selected,
                    ScheduleTrigger.PROFILE_CHANGED,
                    reference_time=now,
                )
