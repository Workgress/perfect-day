from datetime import date, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.schedule.models import Schedule, ScheduleTrigger
from app.modules.schedule.reader import ScheduleReader
from app.modules.tasks.dependencies import get_task_changed_handler
from tests.integration.test_tasks_api import BODY, TasksAPI
from tests.integration.test_tasks_api import alembic_config as alembic_config
from tests.integration.test_tasks_api import auth_api as auth_api
from tests.integration.test_tasks_api import engine as engine
from tests.integration.test_tasks_api import migrated_url as migrated_url
from tests.integration.test_tasks_api import tasks_api as tasks_api

pytestmark = pytest.mark.docker


async def test_create_places_unpinned_task_and_keeps_other_task_and_schedule_on_conflict(
    tasks_api: TasksAPI,
) -> None:
    api = tasks_api.auth
    api.app.dependency_overrides.pop(get_task_changed_handler)
    headers = {"Authorization": f"Bearer {tasks_api.token}"}
    profile = await api.client.patch(
        "/api/v1/me/profile",
        json={"birth_date": "2000-01-01", "birth_time": "12:00:00", "chronotype": "dove"},
        headers=headers,
    )
    assert profile.status_code == 200, profile.text
    completed = await api.client.post(
        "/api/v1/onboarding/complete",
        json={
            "planned_date": BODY["planned_date"],
            "tasks": [{"title": "First task", "type": "routine", "duration_min": 15}],
        },
        headers=headers | {"Idempotency-Key": str(uuid4())},
    )
    assert completed.status_code == 200, completed.text
    day = "2026-11-13"
    payload = BODY | {
        "planned_date": day,
        "type": "routine",
        "duration_min": 15,
        "deadline": f"{day}T18:00:00+05:00",
    }

    async def read_day() -> dict:
        response = await api.client.get(f"/api/v1/schedule?date={day}", headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    first = await tasks_api.request(
        "POST", body=payload | {"start_at": f"{day}T09:00:00+05:00", "schedule_version": 0}
    )
    assert first.status_code == 201, first.text
    before = await read_day()
    request = payload | {"start_at": f"{day}T14:00:00+05:00", "schedule_version": 1}
    response = await tasks_api.request("POST", body=request)
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["status"] == "scheduled" and not created["is_pinned"]
    assert created["pinned_start"] is None
    assert (await tasks_api.request("GET", f"/{created['id']}")).json() == created
    after = await read_day()
    assert after["version"] == 2
    task_slots = {slot["task_id"]: slot for slot in after["slots"] if slot["kind"] == "task"}
    assert task_slots[created["id"]]["start_at"] == f"{day}T09:00:00Z"
    old_slot = next(slot for slot in before["slots"] if slot["task_id"] == first.json()["id"])
    assert task_slots[first.json()["id"]]["start_at"] == old_slot["start_at"]
    assert task_slots[first.json()["id"]]["end_at"] == old_slot["end_at"]
    assert (await tasks_api.request("GET", f"/{first.json()['id']}")).json() == first.json()
    assert after["metrics"]["planned_min"] == before["metrics"]["planned_min"] + 15
    period = await api.client.get(
        "/api/v1/schedule/period",
        params={"from": day, "to": day, "detail": "full"},
        headers=headers,
    )
    assert period.status_code == 200, period.text
    calendar_day = period.json()["days"][0]
    assert calendar_day["occupancy"]["busy_min"] == 30
    assert all(
        window["end_at"] <= f"{day}T09:00:00Z" or window["start_at"] >= f"{day}T09:15:00Z"
        for window in calendar_day["free_windows"]
    )
    listed_before = await tasks_api.request("GET", f"?date={day}")
    stale = await tasks_api.request("POST", body=request)
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "SCHEDULE_VERSION_CONFLICT"
    occupied = await tasks_api.request("POST", body=request | {"schedule_version": 2})
    assert occupied.status_code == 409 and occupied.json()["error"]["code"] == "INTERVAL_OCCUPIED"
    assert occupied.json()["error"]["details"]["conflicting_task_id"] == created["id"]
    assert (await tasks_api.request("GET", f"?date={day}")).json() == listed_before.json()
    assert await read_day() == after

    changed = await tasks_api.request(
        "PATCH", f"/{created['id']}", {"version": created["version"], "duration_min": 20}
    )
    assert changed.status_code == 200, changed.text
    assert (await tasks_api.request("GET", f"/{created['id']}")).json() == changed.json()
    async with AsyncSession(api.engine) as session:
        plan = await session.scalar(
            select(Schedule).where(
                Schedule.user_id == tasks_api.user_id,
                Schedule.date == date.fromisoformat(changed.json()["planned_date"]),
                Schedule.is_active.is_(True),
            )
        )
        assert plan is not None and plan.version == 3
        assert plan.trigger == ScheduleTrigger.TASK_UPDATED
        document = await ScheduleReader(session).get(tasks_api.user_id, plan.date)
        assert document is not None and document.id == plan.id and document.version == 3
        slot = next(slot for slot in document.slots if slot.task_id == UUID(created["id"]))
        assert slot.end_at - slot.start_at == timedelta(minutes=20)
        assert document.metrics.planned_min == 35
        assert not document.unscheduled
