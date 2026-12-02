from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.time import FrozenClock
from app.modules.planner.constraints import ConstraintError
from app.modules.planner.contracts import Interval, PlanSlot
from app.modules.planner.replan import replan_remaining_day
from app.modules.schedule.profile_policy import profile_replan_days
from app.modules.schedule.service import ScheduleService
from app.modules.users.events import ProfileChanged
from tests.unit.test_planner_schedule import DAY, at, context, task


def test_scope_skips_closed_history_and_includes_far_future() -> None:
    now = datetime(2026, 11, 14, 12, tzinfo=UTC)
    assert profile_replan_days(
        "UTC",
        now,
        (
            (date(2026, 11, 13), "UTC"),
            (DAY, "UTC"),
            (date(2027, 1, 1), "Europe/Berlin"),
        ),
    ) == (DAY, date(2027, 1, 1))


def test_scope_uses_each_saved_timezone_when_new_local_date_moves_forward() -> None:
    now = at(23)
    assert profile_replan_days("Pacific/Kiritimati", now, ((DAY, "UTC"),)) == (
        DAY,
        DAY + timedelta(days=1),
    )


@pytest.mark.parametrize("hour,day", [(1, DAY), (11, DAY + timedelta(days=1))])
def test_scope_does_not_replace_closed_history_when_local_date_moves_back(
    hour: int,
    day: date,
) -> None:
    now = datetime(2026, 11, 15, hour, tzinfo=UTC)
    with pytest.raises(AppError) as error:
        profile_replan_days("Etc/GMT+12", now, ((day, "Pacific/Kiritimati"),))
    assert error.value.body.code == "PROFILE_SCHEDULE_CONFLICT"
    assert error.value.body.details["reason_code"] == "CLOSED_DAY_IN_NEW_TIMEZONE"


@pytest.mark.parametrize("timezone", [None, "Not/AZone"])
def test_scope_rejects_missing_or_corrupt_saved_timezone(timezone: str | None) -> None:
    with pytest.raises(AppError) as error:
        profile_replan_days("UTC", at(7), ((DAY, timezone),))
    assert error.value.body.code == "SCHEDULE_RESULT_INCOMPLETE"


@pytest.mark.parametrize("fields", [{"display_name"}, {"chronotype_source"}, set()])
async def test_cosmetic_changes_do_not_read_or_replan_schedules(fields: set[str]) -> None:
    session = AsyncMock(spec=AsyncSession)
    service = ScheduleService(session, FrozenClock(at(7)))
    await service.profile_changed(ProfileChanged(task().ref.task_id, frozenset(fields), at(7)))
    session.execute.assert_not_awaited()
    session.scalar.assert_not_awaited()
    session.begin_nested.assert_not_called()


async def test_batch_uses_one_reference_time_and_holds_owner_lock() -> None:
    session = AsyncMock(spec=AsyncSession)
    service = ScheduleService(session, FrozenClock(at(10)))
    service.repository.lock_user = AsyncMock(return_value=True)
    service.repository.active_timezones = AsyncMock(
        return_value=((DAY + timedelta(days=30), "UTC"),)
    )
    service.profiles.get_profile = AsyncMock(
        return_value=SimpleNamespace(
            timezone="UTC",
            onboarding_completed_at=at(7),
        )
    )
    service.replan = AsyncMock()
    owner = task().ref.task_id
    await service.profile_changed(ProfileChanged(owner, frozenset({"wake_time"}), at(7)))
    service.repository.lock_user.assert_awaited_once_with(owner)
    assert service.replan.await_count == 2
    assert all(call.kwargs["reference_time"] == at(7) for call in service.replan.await_args_list)


def test_timezone_change_replans_flexible_slot_outside_new_day_without_losing_before_state() -> (
    None
):
    item = task(0, 30)
    ctx = context(item)
    ctx = replace(ctx, now=at(7), profile=replace(ctx.profile, timezone="Asia/Yekaterinburg"))
    old = PlanSlot("task", Interval(at(22), at(22, 30)), item.ref)
    result = replan_remaining_day(ctx, (old,), previous_timezone="UTC")
    slot = next(slot for slot in result.plan.slots if slot.task == item.ref)
    assert at(7) <= slot.interval.start < slot.interval.end <= at(13)
    assert result.changes[0].before == old
    assert result.changes[0].kind == "moved"


@pytest.mark.parametrize("protected", ["pinned", "done", "started"])
def test_timezone_change_cannot_discard_protected_interval(protected: str) -> None:
    item = task(0, 30)
    if protected == "pinned":
        item = replace(item, is_pinned=True, pinned_start=at(22))
    elif protected == "done":
        item = replace(item, status="done")
    else:
        item = replace(item, actual_start=at(22))
    ctx = context(item)
    ctx = replace(
        ctx,
        now=at(22, 15) if protected == "started" else at(7),
        profile=replace(ctx.profile, timezone="Asia/Yekaterinburg"),
    )
    old = PlanSlot("task", Interval(at(22), at(22, 30)), item.ref, is_pinned=item.is_pinned)
    with pytest.raises(ConstraintError) as error:
        replan_remaining_day(ctx, (old,), previous_timezone="UTC")
    assert error.value.code == "FIXED_OUTSIDE_DAY"
    assert error.value.task == item.ref


def test_timezone_change_does_not_hide_corrupt_intervals_outside_original_day() -> None:
    item = task(0, 30)
    ctx = context(item)
    ctx = replace(ctx, profile=replace(ctx.profile, timezone="Asia/Yekaterinburg"))
    next_day = at(0) + timedelta(days=1)
    old = PlanSlot("task", Interval(next_day, next_day + timedelta(minutes=30)), item.ref)
    with pytest.raises(ConstraintError) as error:
        replan_remaining_day(ctx, (old,), previous_timezone="UTC")
    assert error.value.code == "FIXED_OUTSIDE_DAY"
