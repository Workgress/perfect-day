from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.security import get_current_user
from app.main import create_app
from app.modules.schedule.dependencies import get_profile_scheduler
from app.modules.users.dependencies import get_profile_changed_handler, get_profile_service
from app.modules.users.service import ProfileService
from tests.unit.test_profile_settings import OWNER
from tests.unit.test_profile_settings import service as service


@pytest.fixture
async def settings_client(service: ProfileService) -> AsyncIterator[AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: service.repository.get_user.return_value
    app.dependency_overrides[get_profile_service] = lambda: service
    app.dependency_overrides[get_profile_changed_handler] = lambda: AsyncMock()
    app.dependency_overrides[get_profile_scheduler] = lambda: AsyncMock()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def test_profile_settings_patch_and_get_return_same_saved_values(
    settings_client: AsyncClient,
) -> None:
    body = {
        "display_name": "  Мария  ",
        "wake_time": "06:30:00",
        "work_days": [5, 1, 3],
        "lunch_start": "13:30:00",
        "lunch_duration_min": 45,
        "short_break_duration_min": 10,
        "long_break_duration_min": 20,
        "short_break_after_min": 75,
        "long_break_after_min": 150,
        "intensity_gap_min": 5,
    }
    response = await settings_client.patch("/api/v1/me/profile", json=body)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    document = response.json()
    assert document["id"] == str(OWNER)
    assert document["display_name"] == "Мария"
    for field, value in body.items():
        if field != "display_name":
            assert document["profile"][field] == (sorted(value) if field == "work_days" else value)
    assert document["profile"]["timezone"] == "Europe/Berlin"
    saved = await settings_client.get("/api/v1/me")
    assert saved.status_code == 200 and saved.json() == document
    assert saved.headers["cache-control"] == "no-store"


async def test_invalid_break_relation_returns_field_error_and_keeps_saved_settings(
    settings_client: AsyncClient,
) -> None:
    before = (await settings_client.get("/api/v1/me")).json()
    response = await settings_client.patch("/api/v1/me/profile", json={"long_break_after_min": 60})
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert error["details"]["fields"][0]["field"] == "body.long_break_after_min"
    assert (await settings_client.get("/api/v1/me")).json() == before


@pytest.mark.parametrize(
    "body",
    [
        {"intensity_gap_min": True},
        {"wake_time": None},
        {"work_days": [1, 1]},
        {"lunch_duration_min": -1},
        {"short_break_duration_min": 0},
    ],
)
async def test_invalid_setting_types_fail_before_service_access(
    settings_client: AsyncClient,
    service: ProfileService,
    body: dict[str, object],
) -> None:
    response = await settings_client.patch("/api/v1/me/profile", json=body)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    service.repository.get_user.assert_not_awaited()
    service.repository.save.assert_not_awaited()
