from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from app.core.errors import AppError
from app.core.security import get_current_user
from app.main import create_app
from app.modules.schedule.calendar_schemas import CalendarPeriodQuery
from app.modules.schedule.read_models import SchedulePeriodReadDay
from app.modules.users.models import UserProfile
from app.modules.users.schemas import ProfileFields
from tests.unit.test_calendar import schedule
from tests.unit.test_schedule_read_api import ReadAPI
from tests.unit.test_schedule_read_api import read_api as read_api


@pytest.fixture
async def calendar_api(read_api: ReadAPI) -> AsyncIterator[ReadAPI]:
    read_api.session.scalar.return_value = UserProfile(
        user_id=read_api.user.id,
        **ProfileFields().model_dump(),
        onboarding_completed_at=datetime(2026, 12, 2, tzinfo=UTC),
    )
    read_api.reader.get_period = AsyncMock()
    read_api.reader.get_period_events = AsyncMock(return_value={})
    read_api.reader.get_period_busy = AsyncMock(return_value={})
    yield read_api


@pytest.mark.parametrize("detail", ["summary", "full"])
async def test_period_returns_saved_and_missing_days_with_no_cache(
    calendar_api: ReadAPI, detail: str
) -> None:
    plan = schedule()
    days = (
        SchedulePeriodReadDay(date=plan.planned_date, schedule=plan, tasks=()),
        SchedulePeriodReadDay(date=plan.planned_date + timedelta(days=1), schedule=None, tasks=()),
    )
    calendar_api.reader.get_period.return_value = days
    response = await calendar_api.client.get(
        "/api/v1/schedule/period",
        params={"from": "2026-12-02", "to": "2026-12-03", "detail": detail},
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["detail"] == detail
    assert body["saved_days"] == body["missing_days"] == 1
    assert body["days"][0]["occupancy"]["free_min"] == 540
    assert body["days"][1]["status"] == "missing"
    assert body["days"][1]["occupancy"] is None
    assert body["occupancy"]["free_min"] == 540
    if detail == "full":
        assert body["days"][0]["schedule"] == plan.model_dump(mode="json")
        assert body["days"][1]["free_windows"] is None
    else:
        assert "schedule" not in body["days"][0]
        assert "free_windows" not in body["days"][0]
    calendar_api.reader.get_period.assert_awaited_once_with(
        calendar_api.user.id,
        CalendarPeriodQuery.model_validate(
            {"from": "2026-12-02", "to": "2026-12-03", "detail": detail}
        ),
    )
    calendar_api.session.flush.assert_not_awaited()
    calendar_api.session.commit.assert_not_awaited()


@pytest.mark.parametrize(
    "query",
    [
        "",
        "from=2026-12-02",
        "to=2026-12-02",
        "from=2026-12-02&to=2026-12-01",
        "from=2026-12-02&to=2027-01-13",
        "from=2026-12-02T00:00:00Z&to=2026-12-03",
        "from=2026-12-02&to=2026-12-03&detail=week",
        "from=2026-12-02&to=2026-12-03&detail=summary&detail=full",
        "from=2026-12-02&from=2026-12-02&to=2026-12-03",
        "from=2026-12-02&to=2026-12-03&timezone=UTC",
        "from=2026-12-02&to=2026-12-03&to=2026-12-03",
        "from=10000-01-01&to=10000-01-02",
    ],
)
async def test_invalid_queries_fail_before_database_access(
    calendar_api: ReadAPI, query: str
) -> None:
    response = await calendar_api.client.get(f"/api/v1/schedule/period?{query}")
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert response.headers["cache-control"] == "no-store"
    calendar_api.reader.get_period.assert_not_awaited()
    calendar_api.session.scalar.assert_not_awaited()


@pytest.mark.parametrize("missing", [False, True])
async def test_period_requires_completed_onboarding(calendar_api: ReadAPI, missing: bool) -> None:
    calendar_api.session.scalar.return_value = None if missing else UserProfile()
    response = await calendar_api.client.get(
        "/api/v1/schedule/period?from=2026-12-02&to=2026-12-02"
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ONBOARDING_REQUIRED"
    calendar_api.reader.get_period.assert_not_awaited()


async def test_period_requires_authentication(calendar_api: ReadAPI) -> None:
    del calendar_api.app.dependency_overrides[get_current_user]
    response = await calendar_api.client.get(
        "/api/v1/schedule/period?from=2026-12-02&to=2026-12-02"
    )
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"
    calendar_api.reader.get_period.assert_not_awaited()


async def test_corrupt_saved_plan_is_not_hidden_as_missing(calendar_api: ReadAPI) -> None:
    calendar_api.reader.get_period.side_effect = AppError(
        409, "SCHEDULE_RESULT_INCOMPLETE", "Error"
    )
    response = await calendar_api.client.get(
        "/api/v1/schedule/period?from=2026-12-02&to=2026-12-02"
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "SCHEDULE_RESULT_INCOMPLETE"


def test_openapi_publishes_required_dates_modes_and_discriminated_response() -> None:
    operation = create_app().openapi()["paths"]["/api/v1/schedule/period"]["get"]
    assert operation["security"] == [{"OAuth2PasswordBearer": []}]
    params = {item["name"]: item for item in operation["parameters"]}
    assert params["from"]["required"] and params["to"]["required"]
    assert params["detail"]["schema"]["default"] == "summary"
    response = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert response["discriminator"]["propertyName"] == "detail"


async def test_missing_period_returns_null_totals_instead_of_404(calendar_api: ReadAPI) -> None:
    calendar_api.reader.get_period.return_value = (
        SchedulePeriodReadDay(date=date(2026, 12, 2), schedule=None, tasks=()),
    )
    response = await calendar_api.client.get(
        "/api/v1/schedule/period?from=2026-12-02&to=2026-12-02"
    )
    assert response.status_code == 200
    assert response.json()["occupancy"] is None


@pytest.mark.parametrize(
    "start,end",
    [
        ("0001-01-01", "0001-01-01"),
        ("9999-12-31", "9999-12-31"),
        ("2028-02-28", "2028-03-01"),
        ("2026-12-28", "2027-01-07"),
        ("2028-01-31", "2028-03-12"),
    ],
)
async def test_empty_calendar_handles_leap_year_and_date_boundaries(
    calendar_api: ReadAPI,
    start: str,
    end: str,
) -> None:
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    days = tuple(first + timedelta(days=index) for index in range((last - first).days + 1))
    calendar_api.reader.get_period.return_value = tuple(
        SchedulePeriodReadDay(date=day, schedule=None, tasks=()) for day in days
    )
    response = await calendar_api.client.get(
        "/api/v1/schedule/period",
        params={"from": start, "to": end, "detail": "full"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert [day["date"] for day in payload["days"]] == [day.isoformat() for day in days]
    assert payload["saved_days"] == 0 and payload["missing_days"] == len(days)
    assert payload["occupancy"] is None


async def test_invalid_profile_is_reported_without_reading_plans(calendar_api: ReadAPI) -> None:
    calendar_api.session.scalar.return_value.timezone = "Not/AZone"
    response = await calendar_api.client.get(
        "/api/v1/schedule/period?from=2026-12-02&to=2026-12-02"
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "PROFILE_INCOMPLETE"
    calendar_api.reader.get_period.assert_not_awaited()


async def test_skipped_local_date_is_validation_error(calendar_api: ReadAPI) -> None:
    plan = schedule(day="2011-12-30", timezone="Pacific/Apia")
    calendar_api.reader.get_period.return_value = (
        SchedulePeriodReadDay(date=plan.planned_date, schedule=plan, tasks=()),
    )
    response = await calendar_api.client.get(
        "/api/v1/schedule/period?from=2011-12-30&to=2011-12-30"
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_calendar_keeps_saved_timezone_after_profile_timezone_change(
    calendar_api: ReadAPI,
) -> None:
    calendar_api.session.scalar.return_value.timezone = "Asia/Yekaterinburg"
    plan = schedule(timezone="Europe/Berlin")
    calendar_api.reader.get_period.return_value = (
        SchedulePeriodReadDay(date=plan.planned_date, schedule=plan, tasks=()),
    )
    response = await calendar_api.client.get(
        "/api/v1/schedule/period?from=2026-12-02&to=2026-12-02&detail=full"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["timezone"] == "Asia/Yekaterinburg"
    assert body["days"][0]["schedule_ref"]["timezone"] == "Europe/Berlin"
    assert body["days"][0]["free_windows"][0]["start_at"] == "2026-12-02T07:00:00Z"
