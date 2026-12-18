import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import FrozenClock
from app.modules.imported_events.models import ImportedEvent
from app.modules.schedule.models import ScheduleTrigger
from app.modules.schedule.planning_schemas import (
    PlacementCheckResponse,
    SchedulePlanningDetails,
    ScheduleReplanResponse,
)
from app.modules.schedule.reader import ScheduleReader
from app.modules.schedule.service import ScheduleService
from app.modules.users.dependencies import get_clock
from app.modules.users.models import User, UserProfile
from tests.db.factories import make_task
from tests.integration.test_schedule_read_api import (
    DAY,
    create_task,
    get_schedule,
    prepare,
    snapshot,
)
from tests.integration.test_schedule_read_api import alembic_config as alembic_config
from tests.integration.test_schedule_read_api import auth_api as auth_api
from tests.integration.test_schedule_read_api import engine as engine
from tests.integration.test_schedule_read_api import migrated_url as migrated_url
from tests.integration.test_schedule_read_api import schedule_api as schedule_api
from tests.integration.test_schedule_read_api import tasks_api as tasks_api
from tests.integration.test_tasks_api import NOW, TasksAPI

pytestmark = pytest.mark.docker


@pytest.mark.parametrize("operation", ["pin", "move", "start-now"])
async def test_imported_busy_is_explained_by_check_and_rechecked_by_task_command(
    schedule_api: TasksAPI, operation: str
) -> None:
    api = schedule_api
    task = await create_task(api)
    plan = (await get_schedule(api)).json()
    own = next(slot for slot in plan["slots"] if slot["task_id"] == task["id"])
    check = {
        "task_id": task["id"],
        "version": task["version"],
        "planned_date": str(DAY),
        "start_at": own["start_at"],
        "end_at": own["end_at"],
    }
    allowed = await call(api, "POST", "check-placement", check)
    assert allowed.status_code == 200 and allowed.json()["allowed"]
    start, end = datetime.fromisoformat(own["start_at"]), datetime.fromisoformat(own["end_at"])
    async with AsyncSession(api.auth.engine) as session, session.begin():
        session.add(
            ImportedEvent(
                user_id=api.user_id,
                source_id="calendar",
                external_id="new-meeting",
                start_at=start,
                end_at=end,
            )
        )
    before = await snapshot(api)
    blocked = await call(api, "POST", "check-placement", check)
    assert blocked.status_code == 200, blocked.text
    refusal = PlacementCheckResponse.model_validate(blocked.json())
    assert not refusal.allowed and len(refusal.reasons) == 1
    assert refusal.reasons[0].code == "EXTERNAL_INTERVAL_OCCUPIED"
    assert refusal.reasons[0].conflicting_task_id is None
    assert "импортированным событием" in refusal.reasons[0].message
    command = {"version": task["version"], "schedule_versions": {str(DAY): plan["version"]}}
    if operation == "start-now":
        api.auth.app.dependency_overrides[get_clock] = lambda: FrozenClock(start)
    else:
        command |= {"planned_date": str(DAY), "start_at": own["start_at"]}
    response = await api.request("POST", f"/{task['id']}/{operation}", command)
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "TASK_MOVE_NOT_ALLOWED"
    assert response.json()["error"]["details"]["reason_code"] == "EXTERNAL_INTERVAL_OCCUPIED"
    assert response.json()["error"]["message"] == refusal.reasons[0].message
    assert response.headers["cache-control"] == "no-store"
    assert await snapshot(api) == before


@pytest.mark.parametrize("protection", ["pinned", "started"])
async def test_replan_http_preserves_external_conflict_and_returns_task_warning(
    schedule_api: TasksAPI, protection: str
) -> None:
    api = schedule_api
    task = await create_task(api)
    original = (await get_schedule(api)).json()
    own = next(item for item in original["slots"] if item["task_id"] == task["id"])
    pinned = await api.request(
        "POST",
        f"/{task['id']}/pin",
        {
            "planned_date": str(DAY),
            "start_at": own["start_at"],
            "version": task["version"],
            "schedule_versions": {str(DAY): original["version"]},
        },
    )
    assert pinned.status_code == 200, pinned.text
    plan = (await get_schedule(api)).json()
    start, end = datetime.fromisoformat(own["start_at"]), datetime.fromisoformat(own["end_at"])
    if protection == "started":
        api.auth.app.dependency_overrides[get_clock] = lambda: FrozenClock(start)
        started = await api.request(
            "POST",
            f"/{task['id']}/start-now",
            {
                "version": pinned.json()["version"],
                "schedule_versions": {str(DAY): plan["version"]},
            },
        )
        assert started.status_code == 200, started.text
        plan = (await get_schedule(api)).json()
    saved = next(item for item in plan["slots"] if item["task_id"] == task["id"])
    async with AsyncSession(api.auth.engine) as session, session.begin():
        session.add(
            ImportedEvent(
                user_id=api.user_id,
                source_id="calendar",
                external_id="conflict",
                start_at=start,
                end_at=end,
            )
        )
    response = await call(
        api,
        "POST",
        "replan",
        {
            "planned_date": str(DAY),
            "schedule_version": plan["version"],
        },
    )
    assert response.status_code == 200, response.text
    result = ScheduleReplanResponse.model_validate(response.json())
    warning = next(
        item for item in result.schedule.warnings if item.code == "EXTERNAL_EVENT_CONFLICT"
    )
    assert str(warning.task_id) == task["id"] and "Интервал задачи сохранён" in warning.message
    assert all(str(change.task_id) != task["id"] for change in result.changes)
    current = (await get_schedule(api)).json()
    protected = next(item for item in current["slots"] if item["task_id"] == task["id"])
    assert {key: value for key, value in protected.items() if key != "id"} == {
        key: value for key, value in saved.items() if key != "id"
    }
    assert current["version"] == plan["version"] + 1
    assert current["warnings"] == response.json()["schedule"]["warnings"]


async def call(api: TasksAPI, method: str, path: str, body: Any = None):
    response = await api.auth.client.request(
        method,
        f"/api/v1/schedule/{path}",
        json=body,
        headers={"Authorization": f"Bearer {api.token}"},
    )
    assert response.headers["cache-control"] == "no-store"
    return response


async def seed_pending(api: TasksAPI) -> str:
    async with AsyncSession(api.auth.engine) as session, session.begin():
        user = await session.get(User, api.user_id)
        assert user is not None
        task = await make_task(session, user, planned_date=DAY, type="routine", duration_min=30)
        return str(task.id)


async def test_profile_conflict_returns_details_and_rolls_back_all_changes(
    schedule_api: TasksAPI,
) -> None:
    api = schedule_api
    await create_task(api)
    future = DAY + timedelta(days=28)
    async with AsyncSession(api.auth.engine) as session, session.begin():
        user = await session.get(User, api.user_id)
        assert user is not None
        task = await make_task(
            session,
            user,
            type="routine",
            duration_min=30,
            planned_date=future,
            is_pinned=True,
            pinned_start=datetime(future.year, future.month, future.day, 11, tzinfo=UTC),
        )
        task_id = str(task.id)
        await ScheduleService(session, FrozenClock(NOW)).replan(
            api.user_id,
            future,
            ScheduleTrigger.INITIAL,
        )
    before = await snapshot(api)
    response = await api.auth.client.patch(
        "/api/v1/me/profile",
        json={"work_end": "15:00:00"},
        headers={"Authorization": f"Bearer {api.token}"},
    )
    assert response.status_code == 409, response.text
    assert response.headers["cache-control"] == "no-store"
    error = response.json()["error"]
    assert error["code"] == "PROFILE_SCHEDULE_CONFLICT"
    assert error["details"]["planned_date"] == future.isoformat()
    assert error["details"]["task_id"] == task_id
    assert error["details"]["reason_code"] == "OUTSIDE_WORK_WINDOW"
    assert await snapshot(api) == before


async def test_name_change_does_not_change_schedule_version(schedule_api: TasksAPI) -> None:
    api = schedule_api
    await create_task(api)
    before = (await get_schedule(api)).json()
    response = await api.auth.client.patch(
        "/api/v1/me/profile",
        json={"display_name": "Новое имя"},
        headers={"Authorization": f"Bearer {api.token}"},
    )
    assert response.status_code == 200 and response.json()["display_name"] == "Новое имя"
    assert (await get_schedule(api)).json() == before


async def test_profile_update_invalidates_previously_read_schedule_version(
    schedule_api: TasksAPI,
) -> None:
    api = schedule_api
    await create_task(api)
    before = (await get_schedule(api)).json()
    response = await api.auth.client.patch(
        "/api/v1/me/profile",
        json={"chronotype": "owl"},
        headers={"Authorization": f"Bearer {api.token}"},
    )
    assert response.status_code == 200, response.text
    current = (await get_schedule(api)).json()
    assert current["version"] == before["version"] + 1
    rejected = await call(
        api,
        "POST",
        "replan",
        {
            "planned_date": DAY.isoformat(),
            "schedule_version": before["version"],
        },
    )
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "SCHEDULE_VERSION_CONFLICT"
    assert (await get_schedule(api)).json() == current


async def test_saved_sleep_settings_control_generation_and_manual_checks(
    schedule_api: TasksAPI,
) -> None:
    api = schedule_api
    updated = await api.auth.client.patch(
        "/api/v1/me/profile",
        json={"wake_time": "16:00:00", "sleep_time": "18:00:00"},
        headers={"Authorization": f"Bearer {api.token}"},
    )
    assert updated.status_code == 200, updated.text
    task = await create_task(api)
    plan = (await get_schedule(api)).json()
    own = next(slot for slot in plan["slots"] if slot["task_id"] == task["id"])
    awake = datetime(DAY.year, DAY.month, DAY.day, 11, tzinfo=UTC)
    sleep = datetime(DAY.year, DAY.month, DAY.day, 13, tzinfo=UTC)
    assert (
        awake
        <= datetime.fromisoformat(own["start_at"])
        < datetime.fromisoformat(own["end_at"])
        <= sleep
    )
    before = await snapshot(api)
    result = await call(
        api,
        "POST",
        "check-placement",
        {
            "task_id": task["id"],
            "version": task["version"],
            "planned_date": DAY.isoformat(),
            "start_at": awake.isoformat(),
            "end_at": (awake + timedelta(minutes=30)).isoformat(),
        },
    )
    assert result.status_code == 200, result.text
    assert result.json()["allowed"]
    rejected = await call(
        api,
        "POST",
        "check-placement",
        {
            "task_id": task["id"],
            "version": task["version"],
            "planned_date": DAY.isoformat(),
            "start_at": (awake - timedelta(minutes=30)).isoformat(),
            "end_at": awake.isoformat(),
        },
    )
    assert rejected.status_code == 200, rejected.text
    assert not rejected.json()["allowed"]
    assert any(reason["code"] == "OUTSIDE_WORK_WINDOW" for reason in rejected.json()["reasons"])
    assert await snapshot(api) == before


async def test_saved_break_rules_control_generation_replan_and_manual_checks(
    schedule_api: TasksAPI,
) -> None:
    api = schedule_api
    updated = await api.auth.client.patch(
        "/api/v1/me/profile",
        json={
            "short_break_after_min": 45,
            "long_break_after_min": 90,
            "short_break_duration_min": 20,
        },
        headers={"Authorization": f"Bearer {api.token}"},
    )
    assert updated.status_code == 200, updated.text
    pinned_start = datetime(DAY.year, DAY.month, DAY.day, 3, tzinfo=UTC)
    async with AsyncSession(api.auth.engine) as session, session.begin():
        user = await session.get(User, api.user_id)
        assert user is not None
        await make_task(
            session,
            user,
            planned_date=DAY,
            type="routine",
            duration_min=60,
            is_pinned=True,
            pinned_start=pinned_start,
        )
    initial = await call(
        api, "POST", "replan", {"planned_date": DAY.isoformat(), "schedule_version": 0}
    )
    assert initial.status_code == 200, initial.text
    task = await create_task(api, duration_min=15)
    plan = (await get_schedule(api)).json()
    assert any(
        slot["kind"] == "break"
        and datetime.fromisoformat(slot["end_at"]) - datetime.fromisoformat(slot["start_at"])
        == timedelta(minutes=20)
        for slot in plan["slots"]
    )
    start = pinned_start + timedelta(minutes=75)
    rejected = await call(
        api,
        "POST",
        "check-placement",
        {
            "task_id": task["id"],
            "version": task["version"],
            "planned_date": DAY.isoformat(),
            "start_at": start.isoformat(),
            "end_at": (start + timedelta(minutes=15)).isoformat(),
        },
    )
    assert rejected.status_code == 200, rejected.text
    assert not rejected.json()["allowed"]
    assert any(
        reason["code"] in {"INSUFFICIENT_BREAK", "INTERVAL_OCCUPIED"}
        for reason in rejected.json()["reasons"]
    )
    replanned = await call(
        api,
        "POST",
        "replan",
        {
            "planned_date": DAY.isoformat(),
            "schedule_version": plan["version"],
        },
    )
    assert replanned.status_code == 200, replanned.text
    assert any(
        slot["kind"] == "break"
        and datetime.fromisoformat(slot["end_at"]) - datetime.fromisoformat(slot["start_at"])
        == timedelta(minutes=20)
        for slot in replanned.json()["schedule"]["slots"]
    )


async def test_details_exposes_one_saved_version_without_writes_or_calculation(
    schedule_api: TasksAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = schedule_api
    task = await create_task(api)
    legacy = (await get_schedule(api)).json()
    before = await snapshot(api)
    calculate = AsyncMock(side_effect=AssertionError("Reading must not replan"))
    monkeypatch.setattr(ScheduleService, "replan", calculate)
    first = await call(api, "GET", f"details?date={DAY}")
    second = await call(api, "GET", f"details?date={DAY}")
    assert first.status_code == 200, first.text
    result = SchedulePlanningDetails.model_validate(first.json())
    assert first.json() == second.json() and first.json()["schedule"] == legacy
    assert result.placement_explanations[0].task_id.hex == task["id"].replace("-", "")
    assert result.placement_explanations[0].explanation
    assert result.recommendations == () and result.unscheduled_explanations == ()
    assert await snapshot(api) == before
    calculate.assert_not_awaited()


async def test_details_exposes_unplaced_reason_and_non_executing_recommendation(
    schedule_api: TasksAPI,
) -> None:
    api = schedule_api
    late = datetime(DAY.year, DAY.month, DAY.day, 16, tzinfo=UTC)
    api.auth.app.dependency_overrides[get_clock] = lambda: FrozenClock(late)
    task = await create_task(api)
    assert task["status"] == "pending" and task["planned_date"] == DAY.isoformat()
    current = await get_schedule(api)
    assert current.status_code == 200, current.text
    replanned = await call(
        api,
        "POST",
        "replan",
        {"planned_date": DAY.isoformat(), "schedule_version": current.json()["version"]},
    )
    assert replanned.status_code == 200, replanned.text
    before = await snapshot(api)
    response = await call(api, "GET", f"details?date={DAY}")
    assert response.status_code == 200, response.text
    result = SchedulePlanningDetails.model_validate(response.json())
    advice = result.recommendations[0]
    assert str(advice.task_id) == task["id"] and advice.from_date == DAY and advice.to_date > DAY
    unplaced = result.unscheduled_explanations[0]
    assert str(unplaced.task_id) == task["id"] and "DATE_CHANGE_FORBIDDEN" in unplaced.reason_codes
    assert "без времени" in unplaced.explanation and "30 мин" in unplaced.explanation
    assert not result.schedule.moves and not result.schedule.slots
    assert await snapshot(api) == before


async def test_check_uses_real_task_versions_and_occupancy_without_saving(
    schedule_api: TasksAPI,
) -> None:
    api = schedule_api
    first, second = await create_task(api), await create_task(api)
    first = (await api.request("GET", f"/{first['id']}")).json()
    plan = (await get_schedule(api)).json()
    slots = {slot["task_id"]: slot for slot in plan["slots"] if slot["task_id"]}
    own, occupied = slots[first["id"]], slots[second["id"]]
    body = {
        "task_id": first["id"],
        "version": first["version"],
        "planned_date": DAY.isoformat(),
        "start_at": own["start_at"],
        "end_at": own["end_at"],
    }
    before = await snapshot(api)
    allowed = await call(api, "POST", "check-placement", body)
    assert allowed.status_code == 200, allowed.text
    assert PlacementCheckResponse.model_validate(allowed.json()).allowed
    blocked = await call(
        api,
        "POST",
        "check-placement",
        body | {"start_at": occupied["start_at"], "end_at": occupied["end_at"]},
    )
    assert blocked.status_code == 200, blocked.text
    result = PlacementCheckResponse.model_validate(blocked.json())
    assert not result.allowed
    assert any(str(reason.conflicting_task_id) == second["id"] for reason in result.reasons)
    stale = await call(api, "POST", "check-placement", body | {"version": first["version"] - 1})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "TASK_VERSION_CONFLICT"
    missing = await call(api, "POST", "check-placement", body | {"task_id": str(uuid4())})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "TASK_NOT_FOUND"
    assert await snapshot(api) == before


async def test_manual_replan_returns_saved_details_and_actual_changes(
    schedule_api: TasksAPI,
) -> None:
    api = schedule_api
    task_id = await seed_pending(api)
    response = await call(
        api, "POST", "replan", {"planned_date": DAY.isoformat(), "schedule_version": 0}
    )
    assert response.status_code == 200, response.text
    result = ScheduleReplanResponse.model_validate(response.json())
    assert result.schedule.version == 1 and not result.schedule.moves
    assert len(result.changes) == 1
    change = result.changes[0]
    assert str(change.task_id) == task_id and change.kind == "added"
    assert change.before is None and change.after is not None
    read = await call(api, "GET", f"details?date={DAY}")
    assert read.json() == result.model_dump(mode="json", exclude={"changes"})
    second = await call(
        api,
        "POST",
        "replan",
        {"planned_date": DAY.isoformat(), "schedule_version": result.schedule.version},
    )
    assert second.status_code == 200, second.text
    assert second.json()["schedule"]["version"] == 2 and second.json()["changes"] == []


@pytest.mark.parametrize("existing", [False, True])
async def test_replan_version_conflict_does_not_calculate_or_write(
    schedule_api: TasksAPI, monkeypatch: pytest.MonkeyPatch, existing: bool
) -> None:
    api = schedule_api
    if existing:
        await create_task(api)
    current = (await get_schedule(api)).json()["version"] if existing else 0
    expected = 0 if existing else 1
    before = await snapshot(api)
    calculate = Mock(side_effect=AssertionError("Stale plans must be rejected before calculation"))
    monkeypatch.setattr("app.modules.schedule.service.replan_remaining_day", calculate)
    response = await call(
        api, "POST", "replan", {"planned_date": DAY.isoformat(), "schedule_version": expected}
    )
    assert response.status_code == 409
    assert response.json()["error"] == {
        "code": "SCHEDULE_VERSION_CONFLICT",
        "message": "Расписание уже изменено, обновите данные",
        "details": {
            "planned_date": DAY.isoformat(),
            "expected_version": expected,
            "current_version": current,
        },
    }
    calculate.assert_not_called()
    assert await snapshot(api) == before


async def test_concurrent_public_replans_with_same_version_have_one_winner(
    schedule_api: TasksAPI,
) -> None:
    api = schedule_api
    await seed_pending(api)
    body = {"planned_date": DAY.isoformat(), "schedule_version": 0}
    responses = await asyncio.wait_for(
        asyncio.gather(call(api, "POST", "replan", body), call(api, "POST", "replan", body)),
        timeout=15,
    )
    assert sorted(response.status_code for response in responses) == [200, 409]
    refused = next(response for response in responses if response.status_code == 409)
    assert refused.json()["error"]["details"] == {
        "planned_date": DAY.isoformat(),
        "expected_version": 0,
        "current_version": 1,
    }
    assert (await get_schedule(api)).json()["version"] == 1


@pytest.mark.parametrize("failure", ["storage", "response", "calculation"])
async def test_replan_rolls_back_if_storage_or_response_preparation_fails(
    schedule_api: TasksAPI, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    api = schedule_api
    await seed_pending(api)
    before = await snapshot(api)
    if failure == "storage":
        save = ScheduleService._save_plan

        async def broken(self, *args):
            await save(self, *args)
            raise RuntimeError("private storage failure")

        monkeypatch.setattr(ScheduleService, "_save_plan", broken)
    elif failure == "response":
        monkeypatch.setattr(
            ScheduleReader,
            "get_details",
            AsyncMock(side_effect=RuntimeError("private response failure")),
        )
    else:
        monkeypatch.setattr(
            "app.modules.schedule.service.replan_remaining_day",
            Mock(side_effect=RuntimeError("private calculation failure")),
        )
    response = await call(
        api, "POST", "replan", {"planned_date": DAY.isoformat(), "schedule_version": 0}
    )
    assert response.status_code == (503 if failure == "calculation" else 500)
    assert response.json()["error"]["code"] == (
        "PLANNER_UNAVAILABLE" if failure == "calculation" else "INTERNAL_ERROR"
    )
    assert "private" not in response.text
    assert await snapshot(api) == before


@pytest.mark.parametrize(
    "query", ["", "date=bad", f"date={DAY}&date={DAY}", f"date={DAY}&user_id=ignored"]
)
async def test_details_rejects_invalid_queries(schedule_api: TasksAPI, query: str) -> None:
    before = await snapshot(schedule_api)
    response = await call(schedule_api, "GET", f"details?{query}")
    assert response.status_code == 422 and response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert await snapshot(schedule_api) == before


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"planned_date": "2026-11-13"},
        {"planned_date": "2026-11-13T00:00:00Z", "schedule_version": 0},
        {"planned_date": "2026-11-13", "schedule_version": 0, "allow_date_change": "false"},
        {"planned_date": "2026-11-13", "schedule_version": 0, "user_id": "ignored"},
        {"planned_date": "2026-11-13", "schedule_version": True},
        {"planned_date": "2026-11-13", "schedule_version": "1"},
        {"planned_date": "2026-11-13", "schedule_version": -1},
    ],
)
async def test_replan_validates_body_before_writes(schedule_api: TasksAPI, body: dict) -> None:
    before = await snapshot(schedule_api)
    response = await call(schedule_api, "POST", "replan", body)
    assert response.status_code == 422
    assert await snapshot(schedule_api) == before


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", f"details?date={DAY}", None),
        ("POST", "replan", {"planned_date": DAY.isoformat(), "schedule_version": 0}),
        (
            "POST",
            "check-placement",
            {
                "task_id": str(uuid4()),
                "version": 1,
                "planned_date": DAY.isoformat(),
                "start_at": "2026-11-13T09:00:00Z",
                "end_at": "2026-11-13T09:30:00Z",
            },
        ),
    ],
)
async def test_planning_methods_require_bearer_auth(
    schedule_api: TasksAPI, method: str, path: str, body: Any
) -> None:
    before = await snapshot(schedule_api)
    response = await schedule_api.auth.client.request(method, f"/api/v1/schedule/{path}", json=body)
    assert response.status_code == 401 and response.headers["cache-control"] == "no-store"
    assert response.headers["www-authenticate"] == "Bearer"
    assert await snapshot(schedule_api) == before


async def test_details_and_check_do_not_expose_another_users_data(schedule_api: TasksAPI) -> None:
    api = schedule_api
    task = await create_task(api)
    email = f"{uuid4().hex}@auth-tests.example.com"
    assert (await api.auth.register(email=email)).status_code == 202
    token = (await api.auth.verify(api.auth.publisher.messages[-1][1])).json()["access_token"]
    await prepare(api, token)
    headers = {"Authorization": f"Bearer {token}"}
    read = await api.auth.client.get(f"/api/v1/schedule/details?date={DAY}", headers=headers)
    assert read.status_code == 404 and read.json()["error"]["code"] == "SCHEDULE_NOT_FOUND"
    checked = await api.auth.client.post(
        "/api/v1/schedule/check-placement",
        headers=headers,
        json={
            "task_id": task["id"],
            "version": task["version"],
            "planned_date": DAY.isoformat(),
            "start_at": "2026-11-13T09:00:00Z",
            "end_at": "2026-11-13T09:30:00Z",
        },
    )
    assert checked.status_code == 404 and checked.json()["error"]["code"] == "TASK_NOT_FOUND"


async def test_replan_requires_explicit_permission_to_change_task_date(
    schedule_api: TasksAPI,
) -> None:
    api = schedule_api
    async with AsyncSession(api.auth.engine) as session, session.begin():
        user = await session.get(User, api.user_id)
        profile = await session.get(UserProfile, api.user_id)
        assert user is not None and profile is not None
        profile.work_days = list(range(1, 8))
        profile.birth_date = DAY - timedelta(days=14)
        profile.birth_at_utc = datetime(
            profile.birth_date.year, profile.birth_date.month, profile.birth_date.day, 7, tzinfo=UTC
        )
        row = await make_task(session, user, planned_date=DAY, duration_min=180)
        task_id = str(row.id)
    blocked = await call(
        api, "POST", "replan", {"planned_date": DAY.isoformat(), "schedule_version": 0}
    )
    assert blocked.status_code == 200, blocked.text
    result = ScheduleReplanResponse.model_validate(blocked.json())
    assert not result.schedule.moves and len(result.unscheduled_explanations) == 1
    assert "DATE_CHANGE_FORBIDDEN" in result.unscheduled_explanations[0].reason_codes
    task = (await api.request("GET", f"/{task_id}")).json()
    assert task["planned_date"] == DAY.isoformat() and task["status"] == "pending"
    allowed = await call(
        api,
        "POST",
        "replan",
        {
            "planned_date": DAY.isoformat(),
            "schedule_version": result.schedule.version,
            "allow_date_change": True,
        },
    )
    assert allowed.status_code == 200, allowed.text
    result = ScheduleReplanResponse.model_validate(allowed.json())
    assert len(result.schedule.moves) == 1 and not result.unscheduled_explanations
    move = result.schedule.moves[0]
    assert str(move.task_id) == task_id and move.from_date == DAY and move.to_date > DAY
    task = (await api.request("GET", f"/{task_id}")).json()
    assert task["planned_date"] == move.to_date.isoformat() and task["status"] == "scheduled"
    target = await call(api, "GET", f"details?date={move.to_date}")
    assert target.status_code == 200, target.text
    assert any(slot["task_id"] == task_id for slot in target.json()["schedule"]["slots"])


async def test_http_replan_preserves_pin_and_early_actual_start(schedule_api: TasksAPI) -> None:
    api = schedule_api
    clock = FrozenClock(datetime(DAY.year, DAY.month, DAY.day, 8, tzinfo=UTC))
    async with AsyncSession(api.auth.engine, expire_on_commit=False) as session, session.begin():
        user = await session.get(User, api.user_id)
        assert user is not None
        pinned = await make_task(
            session,
            user,
            planned_date=DAY,
            duration_min=30,
            is_pinned=True,
            pinned_start=clock.now() + timedelta(hours=1),
        )
        started = await make_task(
            session,
            user,
            planned_date=DAY,
            duration_min=30,
            is_pinned=True,
            pinned_start=clock.now() + timedelta(hours=2),
        )
        initial = await ScheduleService(
            session, FrozenClock(clock.now() - timedelta(hours=1))
        ).replan(user.id, DAY, ScheduleTrigger.TASK_CREATED)
        saved = {
            str(slot.task.task_id): slot.interval
            for slot in initial.plan.slots
            if slot.task is not None
        }
        pinned_id, started_id = str(pinned.id), str(started.id)
        started.is_pinned = False
        started.pinned_start = None
        started.actual_start = clock.now()
    api.auth.app.dependency_overrides[get_clock] = lambda: clock
    version = (await get_schedule(api)).json()["version"]
    response = await call(
        api, "POST", "replan", {"planned_date": DAY.isoformat(), "schedule_version": version}
    )
    assert response.status_code == 200, response.text
    result = ScheduleReplanResponse.model_validate(response.json())
    exposed = {str(item.task_id): item for item in result.placement_explanations}
    for task_id, preservation in ((pinned_id, "pinned"), (started_id, "started")):
        assert exposed[task_id].preservation == preservation
        assert (exposed[task_id].start_at, exposed[task_id].end_at) == (
            saved[task_id].start,
            saved[task_id].end,
        )
    assert exposed[started_id].reason_codes == ("TASK_STARTED",)
    assert (await call(api, "GET", f"details?date={DAY}")).json() == result.model_dump(
        mode="json", exclude={"changes"}
    )


@pytest.mark.parametrize("gate", ["onboarding", "email"])
async def test_all_planning_methods_use_existing_access_gates(
    schedule_api: TasksAPI, gate: str
) -> None:
    api = schedule_api
    task = await create_task(api)
    async with AsyncSession(api.auth.engine) as session, session.begin():
        if gate == "onboarding":
            profile = await session.get(UserProfile, api.user_id)
            assert profile is not None
            profile.onboarding_completed_at = None
        else:
            user = await session.get(User, api.user_id)
            assert user is not None
            user.is_email_verified = False
    before = await snapshot(api)
    for method, path, body in [
        ("GET", f"details?date={DAY}", None),
        ("POST", "replan", {"planned_date": DAY.isoformat(), "schedule_version": 0}),
        (
            "POST",
            "check-placement",
            {
                "task_id": task["id"],
                "version": task["version"],
                "planned_date": DAY.isoformat(),
                "start_at": "2026-11-13T09:00:00Z",
                "end_at": "2026-11-13T09:30:00Z",
            },
        ),
    ]:
        response = await call(api, method, path, body)
        assert response.status_code == (409 if gate == "onboarding" else 403)
        assert response.json()["error"]["code"] == (
            "ONBOARDING_REQUIRED" if gate == "onboarding" else "EMAIL_NOT_VERIFIED"
        )
    assert await snapshot(api) == before


@pytest.mark.parametrize(
    "change",
    [
        {"version": True},
        {"start_at": "2026-11-13T09:00:00"},
        {"end_at": "2026-11-13T09:00:00Z"},
        {"user_id": "ignored"},
    ],
)
async def test_check_validates_body_without_changes(schedule_api: TasksAPI, change: dict) -> None:
    task = await create_task(schedule_api)
    body = {
        "task_id": task["id"],
        "version": task["version"],
        "planned_date": DAY.isoformat(),
        "start_at": "2026-11-13T09:00:00Z",
        "end_at": "2026-11-13T09:30:00Z",
    }
    before = await snapshot(schedule_api)
    response = await call(schedule_api, "POST", "check-placement", body | change)
    assert response.status_code == 422
    assert await snapshot(schedule_api) == before
