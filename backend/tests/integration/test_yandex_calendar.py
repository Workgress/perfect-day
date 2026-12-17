from base64 import b64encode
from datetime import date
from xml.sax.saxutils import escape

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import select

from app.core.security import decode_access_token
from app.modules.auth.oauth_router import get_oauth_http_client
from app.modules.calendar_integrations.models import CalendarConnection, ImportedCalendarEvent
from app.modules.calendar_integrations.yandex import ORIGIN
from tests.integration.test_auth import AuthAPI
from tests.integration.test_auth import alembic_config as alembic_config
from tests.integration.test_auth import auth_api as auth_api
from tests.integration.test_auth import engine as engine
from tests.integration.test_auth import migrated_url as migrated_url
from tests.unit.test_yandex_calendar_client import CALENDAR, discovery, multistatus, row

pytestmark = pytest.mark.docker
BASE = "/api/v1/calendar-integrations"


async def authenticate(api: AuthAPI) -> str:
    assert (await api.register()).status_code == 202
    verified = await api.verify(api.publisher.messages[-1][1])
    assert verified.status_code == 200
    return verified.json()["access_token"]


async def test_yandex_connect_lists_calendars_and_marks_revoked_password(auth_api: AuthAPI) -> None:
    api = auth_api
    api.settings.calendar_credentials_key = SecretStr(Fernet.generate_key().decode("ascii"))
    token = await authenticate(api)
    headers = {"Authorization": f"Bearer {token}"}
    revoked = False

    def handler(request: httpx.Request) -> httpx.Response:
        expected = "Basic " + b64encode(b"owner@yandex.ru:fixture-app-password").decode()
        if revoked or request.headers.get("authorization") != expected:
            return httpx.Response(401)
        if request.method == "REPORT":
            assert request.url.path == CALENDAR
            ical = (
                "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
                "UID:day-off\r\nDTSTAMP:20261201T000000Z\r\nDTSTART;VALUE=DATE:20261217\r\n"
                "SUMMARY:Выходной\r\nTRANSP:TRANSPARENT\r\nEND:VEVENT\r\nEND:VCALENDAR"
            )
            return multistatus(
                row(f"{CALENDAR}day-off.ics", f"<c:calendar-data>{escape(ical)}</c:calendar-data>")
            )
        return discovery(request)

    async def provider():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            yield http

    api.app.dependency_overrides[get_oauth_http_client] = provider
    login = {"login": "owner@yandex.ru", "app_password": "fixture-app-password"}
    wrong = await api.client.post(
        f"{BASE}/yandex/connect", json=login | {"app_password": "wrong"}, headers=headers
    )
    assert wrong.status_code == 400
    assert wrong.json()["error"]["code"] == "CALENDAR_INVALID_CREDENTIALS"
    connected = await api.client.post(f"{BASE}/yandex/connect", json=login, headers=headers)
    assert connected.status_code == 200, connected.text
    assert connected.json() == {"provider": "yandex", "status": "connected"}
    user_id = decode_access_token(token, api.settings).sub
    async with api.app.state.sessionmaker() as session, session.begin():
        ciphertext = await session.scalar(
            select(CalendarConnection.encrypted_credentials).where(
                CalendarConnection.user_id == user_id, CalendarConnection.provider == "yandex"
            )
        )
        assert ciphertext is not None and b"fixture-app-password" not in ciphertext
    listed = await api.client.get(f"{BASE}/yandex/calendars", headers=headers)
    assert listed.status_code == 200 and listed.headers["cache-control"] == "no-store"
    assert [item["name"] for item in listed.json()] == ["Работа"]
    imported = await api.client.post(
        f"{BASE}/yandex/import",
        headers=headers,
        json={
            "calendar_ids": [f"{ORIGIN.rstrip('/')}{CALENDAR}"],
            "from": "2026-12-17",
            "to": "2026-12-17",
        },
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["events_upserted"] == 1
    async with api.app.state.sessionmaker() as session, session.begin():
        imported_event = await session.scalar(
            select(ImportedCalendarEvent)
            .join(CalendarConnection)
            .where(CalendarConnection.user_id == user_id)
        )
        assert imported_event is not None
        assert (imported_event.start_date, imported_event.end_date) == (
            date(2026, 12, 17),
            date(2026, 12, 18),
        )
        assert imported_event.start_at is None and not imported_event.is_busy
    revoked = True
    refused = await api.client.get(f"{BASE}/yandex/calendars", headers=headers)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "CALENDAR_RECONNECT_REQUIRED"
    status = (await api.client.get(BASE, headers=headers)).json()
    assert {"provider": "yandex", "status": "needs_reconnect"} in status
    assert (await api.client.delete(f"{BASE}/yandex", headers=headers)).status_code == 204
    status = (await api.client.get(BASE, headers=headers)).json()
    assert {"provider": "yandex", "status": "disconnected"} in status
