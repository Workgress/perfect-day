from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.calendar_integrations.repository import CalendarEventData, CalendarRepository
from app.modules.imported_events.models import ImportedEvent
from tests.db.factories import make_user
from tests.integration.test_schedule_read_api import DAY, create_task, get_schedule, snapshot
from tests.integration.test_schedule_read_api import alembic_config as alembic_config
from tests.integration.test_schedule_read_api import auth_api as auth_api
from tests.integration.test_schedule_read_api import engine as engine
from tests.integration.test_schedule_read_api import migrated_url as migrated_url
from tests.integration.test_schedule_read_api import schedule_api as schedule_api
from tests.integration.test_schedule_read_api import tasks_api as tasks_api
from tests.integration.test_tasks_api import TasksAPI

pytestmark = pytest.mark.docker


def meeting(
    event_id: str, hour: int, minute: int, duration: int, *, busy: bool = True
) -> CalendarEventData:
    start = datetime.combine(DAY, datetime.min.time(), UTC) + timedelta(hours=hour, minutes=minute)
    return CalendarEventData(
        calendar_id="work",
        event_id=event_id,
        title=event_id,
        is_busy=busy,
        start_at=start,
        end_at=start + timedelta(minutes=duration),
    )


async def test_external_events_keep_conflicting_tasks_and_reserve_time_on_replan(
    schedule_api: TasksAPI,
) -> None:
    api = schedule_api
    headers = {"Authorization": f"Bearer {api.token}"}
    movable = await create_task(api, start_at=f"{DAY}T09:00:00+05:00", schedule_version=0)
    pinned = await create_task(api, start_at=f"{DAY}T14:00:00+05:00", schedule_version=1)
    pin = await api.request(
        "POST",
        f"/{pinned['id']}/pin",
        {
            "version": pinned["version"],
            "planned_date": str(DAY),
            "start_at": f"{DAY}T14:00:00+05:00",
            "schedule_versions": {str(DAY): 2},
        },
    )
    assert pin.status_code == 200, pin.text
    original = (await get_schedule(api)).json()
    before = await snapshot(api)
    next_day = DAY + timedelta(days=1)
    key = SecretStr(Fernet.generate_key().decode("ascii"))
    async with AsyncSession(api.auth.engine) as session, session.begin():
        storage = CalendarRepository(session, key)
        google = await storage.save_connection(api.user_id, "google", "test-google", {})
        yandex = await storage.save_connection(api.user_id, "yandex", "test-yandex", {})
        await storage.upsert_events(
            api.user_id,
            google.id,
            [meeting("Morning", 4, 0, 60), meeting("Free", 5, 0, 30, busy=False)],
        )
        await storage.upsert_events(
            api.user_id,
            yandex.id,
            [
                meeting("Nested", 4, 15, 30),
                meeting("Afternoon", 9, 0, 60),
                CalendarEventData(
                    calendar_id="work",
                    event_id="day-off",
                    title="Day off",
                    is_busy=True,
                    start_date=next_day,
                    end_date=next_day + timedelta(days=1),
                ),
            ],
        )
        session.add(
            ImportedEvent(
                user_id=api.user_id,
                source_id="legacy-calendar",
                external_id="overlapping-meeting",
                start_at=datetime.combine(DAY, datetime.min.time(), UTC)
                + timedelta(hours=4, minutes=45),
                end_at=datetime.combine(DAY, datetime.min.time(), UTC)
                + timedelta(hours=5, minutes=15),
            )
        )
        stranger = await make_user(session, f"{uuid4().hex}@auth-tests.example.com")
        foreign = await storage.save_connection(stranger.id, "google", "someone-else", {})
        await storage.upsert_events(stranger.id, foreign.id, [meeting("Private", 6, 0, 30)])

    overlaid = (await get_schedule(api)).json()
    assert overlaid["slots"] == original["slots"]
    assert overlaid["version"] == original["version"]
    events = {item["title"]: item for item in overlaid["external_events"]}
    assert set(events) == {"Morning", "Nested", "Afternoon", "Free"}
    assert events["Morning"]["provider"] == "google"
    assert events["Nested"]["conflicting_task_ids"] == [movable["id"]]
    assert events["Afternoon"]["conflicting_task_ids"] == [pinned["id"]]
    assert events["Free"]["is_busy"] is False and events["Free"]["conflicting_task_ids"] == []

    period = await api.auth.client.get(
        "/api/v1/schedule/period",
        params={"from": str(DAY), "to": str(next_day), "detail": "full"},
        headers=headers,
    )
    assert period.status_code == 200, period.text
    scheduled, missing = period.json()["days"]
    assert scheduled["occupancy"]["busy_min"] == 135
    free = scheduled["free_windows"]
    assert any(window["start_at"] == f"{DAY}T05:15:00Z" for window in free)
    assert missing["status"] == "missing" and missing["occupancy"] is None
    assert missing["external_events"][0]["start_date"] == str(next_day)

    start_at = f"{DAY}T09:30:00+05:00"
    check = await api.auth.client.post(
        "/api/v1/schedule/check-placement",
        headers=headers,
        json={
            "task_id": movable["id"],
            "version": movable["version"],
            "planned_date": str(DAY),
            "start_at": start_at,
            "end_at": f"{DAY}T10:00:00+05:00",
        },
    )
    assert check.status_code == 200, check.text
    assert check.json()["allowed"] is False
    assert check.json()["reasons"][0]["code"] == "EXTERNAL_INTERVAL_OCCUPIED"
    move = await api.request(
        "POST",
        f"/{movable['id']}/move",
        {
            "version": movable["version"],
            "planned_date": str(DAY),
            "start_at": start_at,
            "schedule_versions": {str(DAY): original["version"]},
        },
    )
    assert move.status_code == 409, move.text
    assert move.json()["error"]["code"] == "TASK_MOVE_NOT_ALLOWED"
    assert move.json()["error"]["details"]["kind"] == "external_event"
    assert (await get_schedule(api)).json() == overlaid
    assert await snapshot(api) == before

    recalculation = await api.auth.client.post(
        "/api/v1/schedule/replan",
        headers=headers,
        json={"planned_date": str(DAY), "schedule_version": original["version"]},
    )
    assert recalculation.status_code == 200, recalculation.text
    plan = recalculation.json()["schedule"]
    slots = {slot["task_id"]: slot for slot in plan["slots"] if slot["kind"] == "task"}
    assert slots[pinned["id"]]["start_at"] == f"{DAY}T09:00:00Z"
    assert slots[pinned["id"]]["is_pinned"] is True
    assert slots[movable["id"]]["start_at"] != f"{DAY}T04:00:00Z"
    assert slots[movable["id"]]["is_pinned"] is False
    assert {event["title"]: event["conflicting_task_ids"] for event in plan["external_events"]} == {
        "Morning": [],
        "Nested": [],
        "Afternoon": [pinned["id"]],
        "Free": [],
    }
