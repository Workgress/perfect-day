"""Deterministic greedy scheduling over immutable task and profile snapshots."""

from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time

from app.core.time import parse_timezone
from app.modules.planner.config import (
    ALGORITHM_VERSION,
    HIGH_INTENSITY_KINDS,
    PRIORITY_ORDER,
    SAME_KIND_PENALTY,
    TASK_CYCLES,
    TASK_INTENSITY,
)
from app.modules.planner.constraints import (
    PreparedDay,
    placement_checker,
    prepare_day,
    summarize_day,
)
from app.modules.planner.contracts import (
    FutureDay,
    Interval,
    PlanContext,
    PlanProfile,
    PlanResult,
    PlanSlot,
    PlanTask,
    PlanWarning,
    TaskKind,
    TaskMove,
    TaskRef,
    TaskStatusChange,
    UnscheduledTask,
)
from app.modules.planner.energy import IntervalScore, score_interval
from app.modules.planner.explanations import explain_move, explain_slots, explain_unscheduled
from app.modules.planner.policy import DayPolicy, day_policy, prepare_policy_day
from app.modules.planner.recommendations import (
    critical_move_unavailable,
    day_recommendations,
    move_recommendation,
    overloaded,
    recommendation_unavailable,
    task_move_recommendation,
)
from app.modules.planner.time_grid import PlannerTimeError as PlannerTimeError
from app.modules.planner.time_grid import TimeGrid as TimeGrid
from app.modules.planner.time_grid import candidate_intervals as candidate_intervals
from app.modules.planner.time_grid import deadline_boundary as deadline_boundary
from app.modules.planner.time_grid import make_time_grid as make_time_grid


@dataclass
class _CalculationCache:
    """Scratch data for one calculation only; never shared across requests or users."""

    ratings: dict[tuple[PlanProfile, TaskKind, int, time | None, Interval], IntervalScore] = field(
        default_factory=dict
    )
    policies: dict[tuple[PlanProfile, date], DayPolicy] = field(default_factory=dict)
    target_budgets: dict[tuple[PlanProfile, datetime, FutureDay], tuple[int, int, int, int]] = (
        field(default_factory=dict)
    )

    failed_targets: set[tuple[PlanProfile, datetime, FutureDay, PlanTask, int]] = field(
        default_factory=set
    )
    conflicting_targets: set[tuple[PlanProfile, datetime, FutureDay]] = field(default_factory=set)

    def fits_target_budget(
        self, context: PlanContext, task: PlanTask, snapshot: FutureDay, policy: DayPolicy
    ) -> bool:
        key = context.profile, context.now, snapshot
        if key in self.conflicting_targets:
            return False
        if key not in self.target_budgets:
            base = PlanContext(
                context.profile,
                snapshot.day,
                context.now,
                snapshot.tasks,
                "replan",
                snapshot.fixed_slots,
                busy_intervals=snapshot.busy_intervals,
            )
            prepared = prepare_day(base, load_factor=policy.load_factor)
            if prepared.warnings:
                self.conflicting_targets.add(key)
                return False
            upper = summarize_day(prepared, required_breaks=())
            intense = sum(
                item.duration_min
                for item in snapshot.tasks
                if item.status != "skipped" and item.kind in HIGH_INTENSITY_KINDS
            )
            self.target_budgets[key] = (
                upper.requested_min,
                upper.capacity_min,
                intense,
                prepared.high_intensity_cap_min,
            )
        requested, capacity, intense, intensity_cap = self.target_budgets[key]
        return (
            requested + task.duration_min <= capacity
            and intense + (task.duration_min if task.kind in HIGH_INTENSITY_KINDS else 0)
            <= intensity_cap
        )

    def policy(self, profile: PlanProfile, day: date) -> DayPolicy:
        key = (profile, day)
        if key not in self.policies:
            self.policies[key] = day_policy(profile, day)
        return self.policies[key]

    def rating(self, profile: PlanProfile, task: PlanTask, interval: Interval) -> IntervalScore:
        key = (profile, task.kind, task.duration_min, task.preferred_start, interval)
        if key not in self.ratings:
            self.ratings[key] = score_interval(profile, task, interval)
        return self.ratings[key]


def _task_order(task: PlanTask) -> tuple[int, int, int, datetime, int, int]:
    if task.ref.task_id is not None:
        created = (
            task.created_at if task.created_at is not None else datetime.min.replace(tzinfo=UTC)
        )
        identity = (0, task.ref.task_id.int)
    else:
        assert task.ref.task_index is not None
        created = datetime.min.replace(tzinfo=UTC)
        identity = (1, task.ref.task_index)
    return (
        PRIORITY_ORDER[task.priority],
        -TASK_INTENSITY[task.kind],
        -task.duration_min,
        created,
        identity[0],
        identity[1],
    )


def sort_tasks(tasks: tuple[PlanTask, ...]) -> tuple[PlanTask, ...]:
    """Priority, intensity, duration, creation time and stable identity; never input order."""
    return tuple(sorted(tasks, key=_task_order))


def _repetition_penalty(
    task: PlanTask, interval: Interval, slots: tuple[PlanSlot, ...], tasks: dict[TaskRef, PlanTask]
) -> float:
    work = [
        slot for slot in slots if slot.task is not None and tasks[slot.task].status != "skipped"
    ]
    left = max(
        (slot for slot in work if slot.interval.end <= interval.start),
        key=lambda slot: slot.interval.end,
        default=None,
    )
    right = min(
        (slot for slot in work if slot.interval.start >= interval.end),
        key=lambda slot: slot.interval.start,
        default=None,
    )
    matches = 0
    for neighbor in (left, right):
        if (
            neighbor is not None
            and neighbor.task is not None
            and tasks[neighbor.task].kind == task.kind
        ):
            matches += 1
    return SAME_KIND_PENALTY * matches


def _build_day(
    prepared: PreparedDay,
    cache: _CalculationCache,
    *,
    critical_level: int,
    excluded: frozenset[TaskRef] = frozenset(),
    rest_shortfall: int = 0,
    stop_on_unplaced: bool = False,
) -> PlanResult:
    context = prepared.context
    tasks = {task.ref: task for task in context.tasks}
    reserved_refs = {slot.task for slot in prepared.reserved_slots if slot.task is not None}
    pending = tuple(
        task
        for task in context.tasks
        if task.status in {"pending", "scheduled"} and task.ref not in reserved_refs | excluded
    )
    placed: tuple[PlanSlot, ...] = ()
    breaks = prepared.required_breaks
    unscheduled = []
    intervals: dict[int, tuple[Interval, ...]] = {}
    check_interval = placement_checker(prepared)
    for task in sort_tasks(pending):
        if rest_shortfall:
            unscheduled.append(UnscheduledTask(task.ref, ("CRITICAL_REST_UNAVAILABLE",)))
            if stop_on_unplaced:
                break
            continue
        best: PlanSlot | None = None
        best_breaks: tuple[PlanSlot, ...] = ()
        failures: set[str] = set()
        if task.duration_min not in intervals:
            intervals[task.duration_min] = candidate_intervals(prepared.grid, task.duration_min)
        candidates = intervals[task.duration_min]
        for interval in candidates:
            check = check_interval(task, interval)
            if not check.allowed:
                failures.update(check.reasons)
                continue
            rating = cache.rating(context.profile, task, interval)
            penalty = _repetition_penalty(task, interval, prepared.reserved_slots + placed, tasks)
            score = rating.total - penalty
            if best is None or best.score is None or score > best.score:
                reasons = ["ENERGY_RANKED"]
                if rating.preference_bonus:
                    reasons.append("PREFERRED_START")
                if penalty:
                    reasons.append("TYPE_REPETITION")
                best = PlanSlot(
                    "task", interval, task=task.ref, score=score, reason_codes=tuple(reasons)
                )
                best_breaks = check.required_breaks
        if best is None:
            if not candidates:
                failures.add(
                    "NO_AVAILABLE_TIME" if not prepared.grid.starts else "NO_CONTIGUOUS_WINDOW"
                )
            unscheduled.append(
                UnscheduledTask(task.ref, ("NO_FEASIBLE_INTERVAL", *sorted(failures)))
            )
            if stop_on_unplaced:
                break
        else:
            placed = (*placed, best)
            breaks = best_breaks
            check_interval = placement_checker(prepared, placed_slots=placed)
    slots = tuple(
        sorted((*prepared.reserved_slots, *placed, *breaks), key=lambda slot: slot.interval.start)
    )
    scheduled = {slot.task for slot in slots if slot.task is not None} | excluded
    status_changes = []
    if context.mode != "preview":
        for task in sort_tasks(context.tasks):
            if task.status == "pending" and task.ref in scheduled:
                status_changes.append(TaskStatusChange(task.ref, "pending", "scheduled"))
            elif task.status == "scheduled" and task.ref not in scheduled:
                status_changes.append(TaskStatusChange(task.ref, "scheduled", "pending"))
    return PlanResult(
        day=context.day,
        timezone=context.profile.timezone,
        algorithm_version=ALGORITHM_VERSION,
        slots=slots,
        unscheduled=tuple(unscheduled),
        metrics=summarize_day(
            prepared, placed_slots=placed, required_breaks=breaks, critical_level=critical_level
        ),
        status_changes=tuple(status_changes),
        warnings=prepared.warnings,
    )


def _find_target(
    context: PlanContext,
    task: PlanTask,
    days: dict[date, FutureDay],
    cache: _CalculationCache,
    *,
    prefer_peak: bool = False,
) -> tuple[FutureDay, PlanResult] | None:
    """Probe supplied occupancy only. Never displace a resident task into unscheduled."""
    candidates = []
    due = deadline_boundary(task.deadline, context.profile.timezone)
    last_day = due.astimezone(parse_timezone(context.profile.timezone)).date() if due else None
    for day, snapshot in sorted(days.items()):
        if day.isoweekday() not in context.profile.work_days:
            continue
        if last_day is not None and day > last_day:
            continue
        policy = cache.policy(context.profile, day)
        cycle = TASK_CYCLES.get(task.kind)
        value = policy.value(cycle) if cycle is not None else 0.0
        if policy.critical.level or value < 0:
            continue
        candidates.append((snapshot, value))
    if prefer_peak:
        candidates.sort(key=lambda item: (item[1] < 0.5, item[0].day))
    for snapshot, _ in candidates:
        if not cache.fits_target_budget(
            context, task, snapshot, cache.policy(context.profile, snapshot.day)
        ):
            continue
        position = sum(_task_order(resident) < _task_order(task) for resident in snapshot.tasks)
        probe_key = (
            context.profile,
            context.now,
            snapshot,
            replace(task, ref=TaskRef(task_index=0), planned_date=snapshot.day, created_at=None),
            position,
        )
        if probe_key in cache.failed_targets:
            continue
        proposed = replace(
            snapshot, tasks=(*snapshot.tasks, replace(task, planned_date=snapshot.day))
        )
        probe = PlanContext(
            context.profile,
            proposed.day,
            context.now,
            proposed.tasks,
            "replan",
            proposed.fixed_slots,
            busy_intervals=proposed.busy_intervals,
        )
        result = _build_schedule(probe, cache, require_complete=True)
        if not result.unscheduled and any(slot.task == task.ref for slot in result.slots):
            return proposed, result
        cache.failed_targets.add(probe_key)
    return None


def build_schedule(
    context: PlanContext,
    *,
    load_factor: float | None = None,
    rest_intervals: tuple[Interval, ...] = (),
) -> PlanResult:
    """Pure deterministic plan with critical-day budgets, moves and recommendations.

    Only replan mode with allow_date_change proposes automatic moves to supplied occupied-day
    snapshots. The returned future plans belong to the same atomic write as those moves.
    Preview/initial never move tasks to conceal an incomplete first plan. Persistence, status
    updates and concurrency checks remain the caller's responsibility (integration stage 8).
    An explicit load_factor is a budget override; it never disables mandatory critical rest.
    """
    return _build_schedule(
        context, _CalculationCache(), load_factor=load_factor, rest_intervals=rest_intervals
    )


def _build_schedule(
    context: PlanContext,
    cache: _CalculationCache,
    *,
    load_factor: float | None = None,
    rest_intervals: tuple[Interval, ...] = (),
    require_complete: bool = False,
) -> PlanResult:
    policy = cache.policy(context.profile, context.day)
    prepared, shortfall = prepare_policy_day(
        context, policy, load_factor=load_factor, rest_intervals=rest_intervals
    )
    fixed = {slot.task for slot in prepared.reserved_slots if slot.task is not None}
    days = {snapshot.day: snapshot for snapshot in context.future_days}
    target_plans: dict[date, PlanResult] = {}
    moves = []
    unavailable = []
    if context.mode == "replan" and context.allow_date_change and policy.critical.level:
        for task in sort_tasks(context.tasks):
            if (
                task.status not in {"pending", "scheduled"}
                or task.is_pinned
                or task.is_date_locked
                or task.actual_start is not None
                or task.ref in fixed
                or task.kind not in {"intellectual", "physical"}
                or (task.priority != "high" and task.duration_min < 60)
            ):
                continue
            found = _find_target(context, task, days, cache)
            if found is None:
                unavailable.append(critical_move_unavailable(task.ref))
                continue
            snapshot, target = found
            days[snapshot.day] = snapshot
            target_plans[snapshot.day] = target
            moves.append(TaskMove(task.ref, context.day, snapshot.day, "MOVED_FROM_CRITICAL_DAY"))
    moved = frozenset(move.task for move in moves)
    result = _build_day(
        prepared,
        cache,
        critical_level=policy.critical.level,
        excluded=moved,
        rest_shortfall=shortfall,
        stop_on_unplaced=require_complete,
    )
    if require_complete and result.unscheduled:
        return result
    date_change_forbidden = {
        task.ref
        for task in context.tasks
        if task.is_date_locked or (context.mode == "replan" and not context.allow_date_change)
    }
    if date_change_forbidden:
        result = replace(
            result,
            unscheduled=tuple(
                replace(item, reason_codes=(*item.reason_codes, "DATE_CHANGE_FORBIDDEN"))
                if item.task in date_change_forbidden
                else item
                for item in result.unscheduled
            ),
        )
        unavailable.extend(
            PlanWarning(
                "DATE_CHANGE_FORBIDDEN",
                task=item.task,
                message=f"Задача не помещается на {context.day.isoformat()}. "
                "Перенос даты запрещён: задача оставлена на выбранной дате без времени.",
                level="warning",
            )
            for item in result.unscheduled
            if item.task in date_change_forbidden
        )
    result = replace(
        result,
        slots=explain_slots(context, result.slots, policy),
        unscheduled=explain_unscheduled(context, result.unscheduled),
        metrics=replace(
            result.metrics,
            moved_min=sum(task.duration_min for task in context.tasks if task.ref in moved),
        ),
    )
    tasks = {task.ref: task for task in context.tasks}
    warnings = [
        *result.warnings,
        *day_recommendations(context, result, policy, shortfall),
        *unavailable,
    ]
    for move in moves:
        target = target_plans[move.to_date]
        message = move_recommendation(
            tasks[move.task], target, cache.policy(context.profile, target.day), automatic=True
        )
        warnings.append(
            PlanWarning(move.reason_code, task=move.task, target_date=move.to_date, message=message)
        )
    future_plans = []
    for _day, target in sorted(target_plans.items()):
        future_plans.append(
            replace(
                target,
                slots=tuple(
                    explain_move(slot, context.day) if slot.task in moved else slot
                    for slot in target.slots
                ),
                status_changes=tuple(
                    change for change in target.status_changes if change.task not in moved
                ),
            )
        )
    # Advisory probes share a tentative occupancy snapshot to avoid collectively overbooking
    # a suggested day. They never enter moves or future_plans and never alter input objects.
    advice_days = dict(days)
    reserved = fixed | moved
    unplaced = {item.task for item in result.unscheduled}
    recommendations = []
    if context.mode != "preview":
        for task in sort_tasks(context.tasks):
            if (
                task.ref in reserved
                or task.ref.task_id is None
                or task.status not in {"pending", "scheduled"}
                or task.is_pinned
                or task.is_date_locked
                or task.actual_start is not None
                or not (task.ref in unplaced or (overloaded(result) and task.priority == "low"))
            ):
                continue
            found = _find_target(context, task, advice_days, cache, prefer_peak=True)
            if found is not None:
                snapshot, target = found
                advice_days[snapshot.day] = snapshot
                recommendation = task_move_recommendation(
                    context,
                    task,
                    target,
                    cache.policy(context.profile, target.day),
                    unplaced=task.ref in unplaced,
                )
                recommendations.append(recommendation)
                warnings.append(
                    PlanWarning(
                        "SUGGESTED_MOVE",
                        task=task.ref,
                        target_date=target.day,
                        message=recommendation.explanation,
                        level="warning",
                    )
                )
            else:
                warnings.append(recommendation_unavailable(task.ref, known_days=bool(advice_days)))
    return replace(
        result,
        moves=tuple(moves),
        warnings=tuple(warnings),
        future_plans=tuple(future_plans),
        recommendations=tuple(recommendations),
    )
