"""Update a saved day while keeping the intervals of its other tasks."""

from dataclasses import replace
from datetime import datetime, timedelta

from app.modules.planner.config import ALGORITHM_VERSION
from app.modules.planner.constraints import (
    ConstraintError,
    day_breaks,
    placement_checker,
    summarize_day,
)
from app.modules.planner.contracts import (
    Interval,
    PlanContext,
    PlanResult,
    PlanSlot,
    PlanTask,
    TaskStatusChange,
    UnscheduledTask,
)
from app.modules.planner.energy import score_interval
from app.modules.planner.explanations import TEMPLATES, explain_slots, explain_unscheduled
from app.modules.planner.policy import day_policy, prepare_policy_day
from app.modules.planner.recommendations import day_recommendations
from app.modules.planner.replan import preserve_reservations, with_profile_lunch
from app.modules.planner.time_grid import candidate_intervals, make_time_grid
from app.modules.schedule.placement import (
    PlacementRejection,
    external_placement_refusal,
    placement_error,
    placement_refusals,
)


def with_pin_state(slot: PlanSlot, is_pinned: bool) -> PlanSlot:
    codes = tuple(code for code in slot.reason_codes if code != "PINNED_BY_USER")
    preservation = slot.preservation
    explanation = slot.explanation
    if is_pinned:
        codes = (*codes, "PINNED_BY_USER")
        preservation = "pinned" if preservation is None else preservation
    elif preservation == "pinned":
        preservation = None
    if not is_pinned and explanation:
        explanation = explanation.replace(TEMPLATES["PINNED_BY_USER"], "").strip() or None
    return replace(
        slot,
        is_pinned=is_pinned,
        preservation=preservation,
        reason_codes=codes,
        explanation=explanation,
    )


def plan_local_day(
    context: PlanContext,
    previous: tuple[PlanSlot, ...],
    *,
    task: PlanTask | None = None,
    start_at: datetime | None = None,
    previous_unscheduled: tuple[UnscheduledTask, ...] = (),
) -> PlanResult:
    preserved = preserve_reservations(context, previous)
    tasks = {item.ref: item for item in context.tasks}
    fixed_refs = {slot.task for slot in preserved}
    placed = tuple(
        slot
        for slot in previous
        if slot.task is not None
        and slot.task not in fixed_refs
        and tasks[slot.task].status != "skipped"
    )
    retained = frozenset(slot.task for slot in placed if slot.task is not None)
    future_systems = tuple(
        replace(slot, preservation="system")
        for slot in previous
        if slot.kind in {"lunch", "rest"} and slot.interval.start > context.now
    )
    fixed = (*preserved, *(slot for slot in future_systems if slot not in preserved))
    grid = make_time_grid(context)
    if not any(slot.kind == "lunch" for slot in fixed):
        fixed = with_profile_lunch(context, grid, fixed)
    context = replace(context, fixed_slots=fixed, include_profile_lunch=False)
    selected = None
    if start_at is not None:
        assert task is not None
        bounds = grid.day_bounds
        duration = timedelta(minutes=task.duration_min)
        if not bounds.start <= start_at < bounds.end or duration > bounds.end - start_at:
            raise placement_error(
                PlacementRejection(
                    "OUTSIDE_SELECTED_DATE",
                    "Интервал выходит за выбранную дату в часовом поясе профиля.",
                ),
                "TASK_PLACEMENT_NOT_ALLOWED",
            )
        selected = Interval(start_at, start_at + duration)
        external_conflict = external_placement_refusal(
            context.busy_intervals, context.profile.timezone, selected
        )
        if external_conflict is not None:
            raise placement_error(external_conflict, "TASK_PLACEMENT_NOT_ALLOWED")

    policy = day_policy(context.profile, context.day)
    occupied = tuple(slot.interval for slot in placed)
    prepared, shortfall = prepare_policy_day(
        context,
        policy,
        occupied_intervals=occupied if selected is None else (*occupied, selected),
    )
    new_systems = tuple(slot for slot in prepared.reserved_slots if slot not in fixed)
    if any(slot.task is not None for slot in new_systems):
        raise ConstraintError("FIXED_SLOT_REQUIRED", "Закреплённая задача отсутствует в плане")
    check = placement_checker(prepared, placed_slots=placed, allow_existing_busy_conflicts=True)
    candidates = (
        (selected,)
        if selected is not None
        else ()
        if task is None
        else candidate_intervals(prepared.grid, task.duration_min)
    )
    best: PlanSlot | None = None
    failures: set[str] = set()
    for candidate in candidates:
        assert task is not None
        evaluation = check(task, candidate)
        codes = evaluation.reasons or (("CRITICAL_REST_UNAVAILABLE",) if shortfall else ())
        if codes:
            if selected is not None:
                refusals = placement_refusals(context, selected, codes, (*prepared.slots, *placed))
                refusal = next(
                    (item for item in refusals if item.code == "INTERVAL_OCCUPIED"), refusals[0]
                )
                raise placement_error(refusal, "TASK_PLACEMENT_NOT_ALLOWED")
            failures.update(codes)
            continue
        score = score_interval(context.profile, task, candidate).total if selected is None else None
        if best is None or (score is not None and best.score is not None and score > best.score):
            best = PlanSlot(
                "task",
                candidate,
                task.ref,
                score=score,
                reason_codes=("ENERGY_RANKED" if selected is None else "TIME_SELECTED_BY_USER",),
                explanation="Время выбрано пользователем." if selected is not None else None,
            )

    if best is None:
        if not candidates:
            failures.add("NO_CONTIGUOUS_WINDOW" if prepared.grid.starts else "NO_AVAILABLE_TIME")
    else:
        new_slot = explain_slots(context, (best,), policy)[0] if selected is None else best
        placed = (*placed, new_slot)

    break_plan = day_breaks(prepared, placed, retained)
    breaks = break_plan.slots
    slots = tuple(
        sorted(
            (*fixed, *placed, *explain_slots(context, (*new_systems, *breaks), policy)),
            key=lambda slot: slot.interval.start,
        )
    )
    scheduled = {slot.task for slot in slots if slot.task is not None}
    past_unscheduled = {item.task: item for item in previous_unscheduled}
    unscheduled = []
    for item in context.tasks:
        if item.status != "pending" or item.ref in scheduled:
            continue
        if item.ref in past_unscheduled:
            unscheduled.append(past_unscheduled[item.ref])
        elif task is not None and item.ref == task.ref:
            reasons = ("NO_FEASIBLE_INTERVAL", *sorted(failures), "DATE_CHANGE_FORBIDDEN")
            unscheduled.extend(explain_unscheduled(context, (UnscheduledTask(task.ref, reasons),)))
        else:
            unscheduled.append(
                UnscheduledTask(item.ref, ("AWAITING_PLACEMENT",), "Время задачи ещё не назначено.")
            )

    result = PlanResult(
        day=context.day,
        timezone=context.profile.timezone,
        algorithm_version=ALGORITHM_VERSION,
        slots=slots,
        unscheduled=tuple(unscheduled),
        metrics=summarize_day(
            prepared,
            placed_slots=placed,
            required_breaks=breaks,
            critical_level=policy.critical.level,
            allow_existing_busy_conflicts=True,
        ),
        status_changes=(
            (TaskStatusChange(task.ref, "pending", "scheduled"),)
            if best is not None and task is not None and task.status == "pending"
            else ()
        ),
    )
    return replace(
        result,
        warnings=(*break_plan.warnings, *day_recommendations(context, result, policy, shortfall)),
    )
