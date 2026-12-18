from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal
from itertools import pairwise
from math import isfinite

from app.core.time import LocalTimeError, parse_timezone
from app.modules.planner.availability import regime_lunch_intervals, subtract_intervals
from app.modules.planner.config import (
    CONTINUOUS_LONG_LIMIT_MINUTES,
    CONTINUOUS_SHORT_LIMIT_MINUTES,
    HIGH_INTENSITY_CAP_MINUTES,
    HIGH_INTENSITY_KINDS,
    INTENSITY_GAP_MINUTES,
    LONG_BREAK_MINUTES,
    SHORT_BREAK_MINUTES,
)
from app.modules.planner.contracts import (
    Interval,
    PlanContext,
    PlanMetrics,
    PlanProfile,
    PlanSlot,
    PlanTask,
    PlanWarning,
    TaskRef,
)
from app.modules.planner.time_grid import (
    PlannerTimeError,
    TimeGrid,
    candidate_intervals,
    deadline_boundary,
    make_time_grid,
)

MINUTE = timedelta(minutes=1)
MICROSECOND = timedelta(microseconds=1)


class ConstraintError(ValueError):
    def __init__(self, code: str, message: str, task: TaskRef | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.task = task


@dataclass(frozen=True, slots=True)
class PreparedDay:
    context: PlanContext
    grid: TimeGrid
    reserved_slots: tuple[PlanSlot, ...]
    required_breaks: tuple[PlanSlot, ...]
    load_factor: float
    capacity_min: int
    high_intensity_cap_min: int
    reserved_task_min: int
    reserved_high_intensity_min: int
    warnings: tuple[PlanWarning, ...] = ()

    @property
    def slots(self) -> tuple[PlanSlot, ...]:
        return tuple(
            sorted(
                (*self.reserved_slots, *self.required_breaks), key=lambda slot: slot.interval.start
            )
        )

    @property
    def over_capacity(self) -> bool:
        return self.reserved_task_min > self.capacity_min

    @property
    def over_intensity_limit(self) -> bool:
        return self.reserved_high_intensity_min > self.high_intensity_cap_min


@dataclass(frozen=True, slots=True)
class PlacementCheck:
    reasons: tuple[str, ...]
    required_breaks: tuple[PlanSlot, ...] = ()

    @property
    def allowed(self) -> bool:
        return not self.reasons


@dataclass(frozen=True, slots=True)
class _BreakPlan:
    slots: tuple[PlanSlot, ...] = ()
    warnings: tuple[PlanWarning, ...] = ()


def overlaps(left: Interval, right: Interval) -> bool:
    return left.start < right.end and right.start < left.end


def _inside(inner: Interval, outer: Interval) -> bool:
    return outer.start <= inner.start < inner.end <= outer.end


def _intersection(left: Interval, right: Interval) -> Interval | None:
    start, end = max(left.start, right.start), min(left.end, right.end)
    return Interval(start, end) if start < end else None


def _uncovered(interval: Interval, covered: tuple[PlanSlot, ...]) -> tuple[Interval, ...]:
    cursor = interval.start
    result = []
    for slot in sorted(covered, key=lambda item: item.interval.start):
        part = _intersection(interval, slot.interval)
        if part is None or part.end <= cursor:
            continue
        if cursor < part.start:
            result.append(Interval(cursor, part.start))
        cursor = max(cursor, part.end)
    if cursor < interval.end:
        result.append(Interval(cursor, interval.end))
    return tuple(result)


def _capacity(
    work: Interval | tuple[Interval, ...],
    slots: tuple[PlanSlot, ...],
    factor: float,
    busy_intervals: tuple[Interval, ...] = (),
) -> int:
    usable_us = 0
    systems = sorted(
        (slot for slot in slots if slot.kind != "task"), key=lambda slot: slot.interval.start
    )
    windows = (work,) if isinstance(work, Interval) else work
    for window in subtract_intervals(windows, busy_intervals):
        cursor = window.start
        for slot in systems:
            start = max(window.start, slot.interval.start)
            end = min(window.end, slot.interval.end)
            if start >= end or end <= cursor:
                continue
            if cursor < start:
                usable_us += (start - cursor) // MICROSECOND
            cursor = end
        if cursor < window.end:
            usable_us += (window.end - cursor) // MICROSECOND
    return int(Decimal(usable_us) * Decimal(str(factor)) / Decimal(60_000_000))


def _totals(context: PlanContext, slots: tuple[PlanSlot, ...]) -> tuple[int, int]:
    tasks = {task.ref: task for task in context.tasks}
    total = intense = 0
    for slot in slots:
        if slot.task is not None:
            task = tasks[slot.task]
            if task.status == "skipped":
                continue
            total += task.duration_min
            if task.kind in HIGH_INTENSITY_KINDS:
                intense += task.duration_min
    return total, intense


def _validate_slots(context: PlanContext, grid: TimeGrid, slots: tuple[PlanSlot, ...]) -> None:
    tasks = {task.ref: task for task in context.tasks}
    refs = []
    for slot in slots:
        if not _inside(slot.interval, grid.day_bounds):
            raise ConstraintError(
                "FIXED_OUTSIDE_DAY", "Сохранённый интервал находится вне дня", slot.task
            )
        if slot.task is None:
            continue
        refs.append(slot.task)
        if slot.task not in tasks:
            raise ConstraintError("TASK_CONTEXT_MISMATCH", "Неизвестная задача", slot.task)
        task = tasks[slot.task]
        historical = slot.preservation in {"done", "started", "past"} or (
            slot.preservation == "pinned" and slot.interval.start <= context.now
        )
        if slot.preservation == "system":
            raise ConstraintError(
                "FIXED_TASK_MISMATCH", "Задача не является системным интервалом", slot.task
            )
        if (
            task.status == "skipped" and not historical
        ) or slot.interval.end - slot.interval.start != task.duration_min * MINUTE:
            raise ConstraintError("FIXED_TASK_MISMATCH", "Слот не соответствует задаче", slot.task)
        if slot.is_pinned != task.is_pinned or (
            task.is_pinned and slot.interval.start != task.pinned_start
        ):
            raise ConstraintError(
                "FIXED_TASK_MISMATCH", "Закреплённое начало не совпадает", slot.task
            )
        if slot.preservation is None and slot.interval.start < context.now:
            raise ConstraintError("PAST_START", "Новое размещение находится в прошлом", slot.task)
        if slot.preservation == "pinned" and not task.is_pinned:
            raise ConstraintError("FIXED_TASK_MISMATCH", "Задача не закреплена", slot.task)
        if not historical and not any(_inside(slot.interval, work) for work in grid.work_intervals):
            raise ConstraintError(
                "OUTSIDE_WORK_WINDOW", "Закрепление находится вне рабочего окна", slot.task
            )
        if (
            not historical
            and slot.preservation != "pinned"
            and any(overlaps(slot.interval, busy) for busy in context.busy_intervals)
        ):
            raise ConstraintError(
                "EXTERNAL_INTERVAL_OCCUPIED", "Интервал занят внешним событием", slot.task
            )
        due = None if historical else deadline_boundary(task.deadline, context.profile.timezone)
        if not historical and due is not None and slot.interval.end > due:
            raise ConstraintError("DEADLINE_EXCEEDED", "Закрепление нарушает дедлайн", slot.task)
        if slot.preservation == "done" and task.status != "done":
            raise ConstraintError("FIXED_TASK_MISMATCH", "Задача не выполнена", slot.task)
        if slot.preservation == "started" and not (
            (
                slot.interval.start <= context.now
                or (task.actual_start is not None and task.actual_start <= context.now)
            )
            and context.now < slot.interval.end
        ):
            raise ConstraintError(
                "FIXED_TASK_MISMATCH", "Задача ещё не началась или уже закончилась", slot.task
            )
        if slot.preservation == "past" and slot.interval.end > context.now:
            raise ConstraintError("FIXED_TASK_MISMATCH", "Интервал ещё не завершился", slot.task)
    if len(refs) != len(set(refs)):
        raise ConstraintError("TASK_ALREADY_RESERVED", "Для задачи заданы повторные интервалы")
    ordered = sorted(slots, key=lambda slot: slot.interval.start)
    for left, right in pairwise(ordered):
        if overlaps(left.interval, right.interval):
            raise ConstraintError(
                "INTERVAL_OCCUPIED", "Фиксированные интервалы пересекаются", right.task
            )


def profile_lunch(context: PlanContext, grid: TimeGrid) -> PlanSlot | None:
    """Profile lunch clipped to work; the remaining-day adapter decides what is historical."""
    lunches = profile_lunches(context, grid)
    return lunches[0] if lunches else None


def profile_lunches(context: PlanContext, grid: TimeGrid) -> tuple[PlanSlot, ...]:
    try:
        lunches = regime_lunch_intervals(context.day, context.profile)
    except LocalTimeError as exc:
        raise PlannerTimeError("lunch_start", exc.code, str(exc)) from exc
    except OverflowError as exc:
        raise PlannerTimeError(
            "lunch_start", "DATE_RANGE_UNSUPPORTED", "Обед выходит за диапазон дат"
        ) from exc
    return tuple(
        PlanSlot("lunch", clipped, preservation="system")
        for lunch in lunches
        for work in grid.work_intervals
        if (clipped := _intersection(lunch, work)) is not None
    )


def required_break_minutes(
    left: PlanTask, right: PlanTask, continuous_min: int, *, profile: PlanProfile | None = None
) -> int:
    if type(continuous_min) is not int or continuous_min < left.duration_min:
        raise ValueError("continuous_min must include the preceding task")
    required = 0
    intensity_gap = profile.intensity_gap_min if profile is not None else INTENSITY_GAP_MINUTES
    short_after = (
        profile.short_break_after_min if profile is not None else CONTINUOUS_SHORT_LIMIT_MINUTES
    )
    long_after = (
        profile.long_break_after_min if profile is not None else CONTINUOUS_LONG_LIMIT_MINUTES
    )
    short = profile.short_break_duration_min if profile is not None else SHORT_BREAK_MINUTES
    long = profile.long_break_duration_min if profile is not None else LONG_BREAK_MINUTES
    if left.kind in HIGH_INTENSITY_KINDS and right.kind in HIGH_INTENSITY_KINDS:
        required = intensity_gap
    if continuous_min > short_after:
        required = max(required, short)
    if continuous_min > long_after or left.kind == right.kind == "intellectual":
        required = max(required, long)
    return required


def _external_break_warning(task: TaskRef) -> PlanWarning:
    return PlanWarning(
        "EXTERNAL_BREAK_CONFLICT",
        task=task,
        message="Внешняя занятость не оставляет времени для обязательного "
        "перерыва между сохранёнными задачами. Интервалы задач сохранены; "
        "конфликт требует ручного разрешения.",
        level="warning",
    )


def _breaks(
    context: PlanContext,
    slots: tuple[PlanSlot, ...],
    work_windows: tuple[Interval, ...],
    tasks: dict[TaskRef, PlanTask] | None = None,
    retained: frozenset[TaskRef] = frozenset(),
) -> _BreakPlan:
    if tasks is None:
        tasks = {task.ref: task for task in context.tasks}
    work = sorted(
        (slot for slot in slots if slot.task is not None and tasks[slot.task].status != "skipped"),
        key=lambda slot: slot.interval.start,
    )
    if not work:
        return _BreakPlan()
    systems = tuple(slot for slot in slots if slot.kind != "task")
    result = []
    warnings = []
    first_ref = work[0].task
    assert first_ref is not None
    continuous = tasks[first_ref].duration_min
    external_continuity = False
    for left_slot, right_slot in pairwise(work):
        left_ref, right_ref = left_slot.task, right_slot.task
        assert left_ref is not None and right_ref is not None
        left, right = tasks[left_ref], tasks[right_ref]
        gap = right_slot.interval.start - left_slot.interval.end
        free_gap: tuple[Interval, ...] = ()
        effective_gap = max(gap, timedelta())
        if context.busy_intervals and gap > timedelta():
            free_gap = subtract_intervals(
                (Interval(left_slot.interval.end, right_slot.interval.start),),
                context.busy_intervals,
            )
            effective_gap = max((part.end - part.start for part in free_gap), default=timedelta())
        both_preserved = (left_slot.preservation is not None or left_ref in retained) and (
            right_slot.preservation is not None or right_ref in retained
        )
        required = required_break_minutes(left, right, continuous, profile=context.profile)
        historical_right = (
            right_slot.preservation is not None and right_slot.interval.start <= context.now
        )
        if not historical_right and gap < required * MINUTE:
            if external_continuity and both_preserved:
                warnings.append(_external_break_warning(right.ref))
                continuous += right.duration_min
                continue
            raise ConstraintError(
                "INSUFFICIENT_BREAK", "Недостаточный перерыв между задачами", right.ref
            )
        if required and not historical_right:
            break_start = left_slot.interval.end
            if context.busy_intervals:
                available = next(
                    (part for part in free_gap if part.end - part.start >= required * MINUTE), None
                )
                if available is None:
                    if both_preserved:
                        warnings.append(_external_break_warning(right.ref))
                        continuous += right.duration_min
                        external_continuity = True
                        continue
                    raise ConstraintError(
                        "INSUFFICIENT_BREAK",
                        "Внешняя занятость не оставляет времени для перерыва",
                        right.ref,
                    )
                break_start = available.start
            for window in work_windows:
                start = max(break_start, context.now, window.start)
                end = min(break_start + required * MINUTE, window.end)
                if start >= end:
                    continue
                for interval in _uncovered(Interval(start, end), systems):
                    reason = (
                        "BETWEEN_INTELLECTUAL_TASKS"
                        if left.kind == right.kind == "intellectual"
                        else "BREAK_AFTER_LONG_WORK"
                        if continuous > context.profile.short_break_after_min
                        else "BETWEEN_INTENSIVE_TASKS"
                    )
                    result.append(
                        PlanSlot("break", interval, preservation="system", reason_codes=(reason,))
                    )
        rested = effective_gap >= context.profile.short_break_duration_min * MINUTE
        external_continuity = not rested and (
            external_continuity or gap >= context.profile.short_break_duration_min * MINUTE
        )
        continuous = right.duration_min if rested else continuous + right.duration_min
    return _BreakPlan(tuple(result), tuple(warnings))


def _external_warnings(
    context: PlanContext,
    slots: tuple[PlanSlot, ...],
    retained: frozenset[TaskRef] = frozenset(),
) -> tuple[PlanWarning, ...]:
    if not context.busy_intervals:
        return ()
    tz = parse_timezone(context.profile.timezone)
    labels = {
        "pinned": "Закреплённая задача",
        "started": "Начатая задача",
        "done": "Выполненная задача",
        "past": "Исторический интервал задачи",
    }
    warnings = []
    for slot in slots:
        if slot.task is None or (slot.preservation not in labels and slot.task not in retained):
            continue
        busy = min(
            (item for item in context.busy_intervals if overlaps(slot.interval, item)),
            key=lambda item: (item.start, item.end),
            default=None,
        )
        if busy is None:
            continue
        start, end = busy.start.astimezone(tz), busy.end.astimezone(tz)
        clock_format = "%H:%M %z" if start.date() == end.date() else "%d.%m.%Y %H:%M %z"
        warnings.append(
            PlanWarning(
                "EXTERNAL_EVENT_CONFLICT",
                task=slot.task,
                message=f"{labels.get(slot.preservation or '', 'Сохранённая задача')} "
                "пересекается с импортированной занятостью "
                f"с {start:{clock_format}} до {end:{clock_format}}. "
                "Интервал задачи сохранён; конфликт требует ручного разрешения.",
                level="warning",
            )
        )
    return tuple(warnings)


def prepare_day(
    context: PlanContext, *, load_factor: float = 1.0, rest_intervals: tuple[Interval, ...] = ()
) -> PreparedDay:
    if isinstance(load_factor, bool) or not isfinite(load_factor) or not 0 < load_factor <= 1:
        raise ValueError("load_factor must be finite and in (0, 1]")
    grid = make_time_grid(context)
    slots = list(context.fixed_slots)
    by_ref = {slot.task: slot for slot in slots if slot.task is not None}
    for task in context.tasks:
        if task.status == "done" and task.ref not in by_ref:
            raise ConstraintError(
                "FIXED_SLOT_REQUIRED", "Для выполненной задачи нужен сохранённый слот", task.ref
            )
        if task.is_pinned and task.status != "skipped" and task.ref not in by_ref:
            assert task.pinned_start is not None
            if not grid.day_bounds.start <= task.pinned_start < grid.day_bounds.end or (
                task.duration_min * MINUTE > grid.day_bounds.end - task.pinned_start
            ):
                raise ConstraintError(
                    "FIXED_OUTSIDE_DAY", "Закрепление выходит за границы дня", task.ref
                )
            slots.append(
                PlanSlot(
                    "task",
                    Interval(task.pinned_start, task.pinned_start + task.duration_min * MINUTE),
                    task=task.ref,
                    is_pinned=True,
                    preservation="pinned",
                )
            )
    for lunch in profile_lunches(context, grid) if context.include_profile_lunch else ():
        if not any(slot.kind == "lunch" and slot.interval == lunch.interval for slot in slots):
            slots.append(lunch)
    for interval in rest_intervals:
        if (
            not any(_inside(interval, work) for work in grid.work_intervals)
            or interval.start < context.now
        ):
            raise ConstraintError(
                "INVALID_REST_INTERVAL", "Новый отдых должен находиться в доступном рабочем окне"
            )
        if any(overlaps(interval, busy) for busy in context.busy_intervals):
            raise ConstraintError(
                "EXTERNAL_INTERVAL_OCCUPIED", "Отдых пересекается с внешней занятостью"
            )
        if not any(slot.kind == "rest" and slot.interval == interval for slot in slots):
            slots.append(PlanSlot("rest", interval, preservation="system"))
    reserved = tuple(slots)
    _validate_slots(context, grid, reserved)
    break_plan = _breaks(context, reserved, grid.work_intervals)
    breaks = break_plan.slots
    _validate_slots(context, grid, reserved + breaks)
    reserved = tuple(sorted(reserved, key=lambda slot: slot.interval.start))
    total, intense = _totals(context, reserved)
    return PreparedDay(
        context=context,
        grid=grid,
        reserved_slots=reserved,
        required_breaks=breaks,
        load_factor=float(load_factor),
        capacity_min=_capacity(
            grid.work_intervals, reserved + breaks, load_factor, context.busy_intervals
        ),
        high_intensity_cap_min=int(Decimal(HIGH_INTENSITY_CAP_MINUTES) * Decimal(str(load_factor))),
        reserved_task_min=total,
        reserved_high_intensity_min=intense,
        warnings=(*_external_warnings(context, reserved), *break_plan.warnings),
    )


def check_placement(
    prepared: PreparedDay,
    task: PlanTask,
    interval: Interval,
    *,
    placed_slots: tuple[PlanSlot, ...] = (),
    allow_existing_busy_conflicts: bool = False,
) -> PlacementCheck:
    """placed_slots holds accepted tasks; returned required_breaks replaces prior derived breaks."""
    return placement_checker(
        prepared,
        placed_slots=placed_slots,
        allow_existing_busy_conflicts=allow_existing_busy_conflicts,
    )(task, interval)


def placement_checker(
    prepared: PreparedDay,
    *,
    placed_slots: tuple[PlanSlot, ...] = (),
    allow_existing_busy_conflicts: bool = False,
) -> Callable[[PlanTask, Interval], PlacementCheck]:
    """Validate one immutable accepted snapshot once, then evaluate many candidates.

    Rebuild the checker after accepting a task. Public check_placement still validates every
    externally supplied snapshot, and summarize_day independently validates the final result.
    """
    occupied = prepared.reserved_slots + placed_slots
    # Manual checks use the saved placements until replan moves ordinary tasks.
    # Only their old occupancy can conflict; the candidate still uses current busy time.
    validation_context = (
        replace(prepared.context, busy_intervals=())
        if allow_existing_busy_conflicts
        else prepared.context
    )
    _validate_slots(validation_context, prepared.grid, occupied)
    tasks = {task.ref: task for task in prepared.context.tasks}
    reserved = {slot.task for slot in occupied if slot.task is not None}
    totals = _totals(prepared.context, occupied)
    retained = (
        frozenset(slot.task for slot in placed_slots if slot.task is not None)
        if allow_existing_busy_conflicts
        else frozenset()
    )

    def check(task: PlanTask, interval: Interval) -> PlacementCheck:
        if tasks.get(task.ref) != task:
            raise ConstraintError(
                "TASK_CONTEXT_MISMATCH", "Задача не принадлежит контексту", task.ref
            )
        return _check_candidate(
            prepared, task, interval, occupied, tasks, reserved, totals, retained
        )

    return check


def _check_candidate(
    prepared: PreparedDay,
    task: PlanTask,
    interval: Interval,
    occupied: tuple[PlanSlot, ...],
    tasks: dict[TaskRef, PlanTask],
    reserved: set[TaskRef],
    totals: tuple[int, int],
    retained: frozenset[TaskRef],
) -> PlacementCheck:
    context = prepared.context
    reasons = []
    inactive = task.status in {"done", "skipped"}
    already_reserved = task.ref in reserved
    if inactive:
        reasons.append("TASK_INACTIVE")
    if already_reserved:
        reasons.append("TASK_ALREADY_RESERVED")
    if interval.end - interval.start != task.duration_min * MINUTE:
        reasons.append("DURATION_MISMATCH")
    if not any(_inside(interval, work) for work in prepared.grid.work_intervals):
        reasons.append("OUTSIDE_WORK_WINDOW")
    if interval.start < context.now:
        reasons.append("PAST_START")
    due = (
        None
        if inactive or already_reserved
        else deadline_boundary(task.deadline, context.profile.timezone)
    )
    if due is not None and interval.end > due:
        reasons.append("DEADLINE_EXCEEDED")
    if any(overlaps(interval, slot.interval) for slot in occupied):
        reasons.append("INTERVAL_OCCUPIED")
    if any(overlaps(interval, busy) for busy in context.busy_intervals):
        reasons.append("EXTERNAL_INTERVAL_OCCUPIED")
    if reasons:
        return PlacementCheck(tuple(reasons))
    prospective = (*occupied, PlanSlot("task", interval, task=task.ref))
    try:
        breaks = _breaks(context, prospective, prepared.grid.work_intervals, tasks, retained).slots
    except ConstraintError as exc:
        return PlacementCheck((exc.code,))
    capacity = _capacity(
        prepared.grid.work_intervals,
        prospective + breaks,
        prepared.load_factor,
        context.busy_intervals,
    )
    total = totals[0] + task.duration_min
    intense = totals[1] + (task.duration_min if task.kind in HIGH_INTENSITY_KINDS else 0)
    if total > capacity:
        reasons.append("DAY_CAPACITY_EXCEEDED")
    if task.kind in HIGH_INTENSITY_KINDS and intense > prepared.high_intensity_cap_min:
        reasons.append("INTENSITY_CAPACITY_EXCEEDED")
    return PlacementCheck(tuple(reasons), breaks if not reasons else ())


def feasible_intervals(
    prepared: PreparedDay, task: PlanTask, *, placed_slots: tuple[PlanSlot, ...] = ()
) -> tuple[Interval, ...]:
    if task not in prepared.context.tasks:
        raise ConstraintError("TASK_CONTEXT_MISMATCH", "Задача не принадлежит контексту", task.ref)
    check = placement_checker(prepared, placed_slots=placed_slots)
    return tuple(
        interval
        for interval in candidate_intervals(prepared.grid, task.duration_min)
        if check(task, interval).allowed
    )


def summarize_day(
    prepared: PreparedDay,
    *,
    placed_slots: tuple[PlanSlot, ...] = (),
    required_breaks: tuple[PlanSlot, ...] | None = None,
    critical_level: int = 0,
    allow_existing_busy_conflicts: bool = False,
) -> PlanMetrics:
    """Validate the final slot snapshot and measure its actual duration budgets."""
    if type(critical_level) is not int or not 0 <= critical_level <= 3:
        raise ValueError("critical_level must be an integer from 0 to 3")
    breaks = prepared.required_breaks if required_breaks is None else required_breaks
    slots = (*prepared.reserved_slots, *placed_slots, *breaks)
    validation_context = (
        replace(prepared.context, busy_intervals=())
        if allow_existing_busy_conflicts
        else prepared.context
    )
    _validate_slots(validation_context, prepared.grid, slots)
    planned, intense = _totals(prepared.context, slots)
    return PlanMetrics(
        requested_min=sum(
            task.duration_min for task in prepared.context.tasks if task.status != "skipped"
        ),
        planned_min=planned,
        capacity_min=_capacity(
            prepared.grid.work_intervals,
            slots,
            prepared.load_factor,
            prepared.context.busy_intervals,
        ),
        high_intensity_min=intense,
        critical_level=critical_level,
        load_factor=prepared.load_factor,
    )


def day_breaks(
    prepared: PreparedDay, placed_slots: tuple[PlanSlot, ...], retained: frozenset[TaskRef]
) -> _BreakPlan:
    slots = prepared.reserved_slots + placed_slots
    breaks = _breaks(prepared.context, slots, prepared.grid.work_intervals, retained=retained)
    return _BreakPlan(
        breaks.slots,
        (
            *_external_warnings(prepared.context, slots, retained),
            *breaks.warnings,
        ),
    )
