import asyncio
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr
from sqlalchemy import select

from app.core.security import decode_access_token
from app.modules.auth.models import ExternalIdentity
from app.modules.auth.oauth_router import get_oauth_http_client
from app.modules.calendar_integrations.google import EVENTS_SCOPE, LIST_SCOPE
from app.modules.calendar_integrations.models import CalendarConnection, ImportedCalendarEvent
from app.modules.calendar_integrations.repository import CalendarRepository
from app.modules.users.models import UserProfile
from tests.auth.test_oauth_provider import google_token, jwks
from tests.auth.test_oauth_provider import signing_key as signing_key
from tests.integration.test_auth import AuthAPI
from tests.integration.test_auth import alembic_config as alembic_config
from tests.integration.test_auth import auth_api as auth_api
from tests.integration.test_auth import engine as engine
from tests.integration.test_auth import migrated_url as migrated_url

pytestmark = pytest.mark.docker
BASE = "/api/v1/calendar-integrations"
OAUTH = f"{BASE}/google/oauth"
PROVIDER_CODE = "google-code-for-calendar"
PROVIDER_REFRESH_TOKEN = "google-calendar-refresh-token"


class GoogleStub:
    def __init__(self, signing_key: rsa.RSAPrivateKey) -> None:
        self.signing_key = signing_key
        self.nonce = ""
        self.scopes = f"openid {LIST_SCOPE} {EVENTS_SCOPE}"
        self.expires_in = 3600
        self.reject_access = False
        self.reject_initial_access = False
        self.revoke_refresh = False
        self.exchanges = 0
        self.refreshes = 0
        self.pages: list[str | None] = []
        self.event_pages: dict[str, list[dict]] = {}
        self.event_requests: list[str] = []
        self.failed_calendar: str | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            form = parse_qs(request.content.decode())
            if form["grant_type"] == ["refresh_token"]:
                self.refreshes += 1
                assert form["refresh_token"] == [PROVIDER_REFRESH_TOKEN]
                if self.revoke_refresh:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(
                    200,
                    json={
                        "access_token": "updated-google-access",
                        "expires_in": 3600,
                        "token_type": "Bearer",
                    },
                )
            self.exchanges += 1
            assert form["code"] == [PROVIDER_CODE]
            assert form["code_verifier"][0]
            return httpx.Response(
                200,
                json={
                    "id_token": google_token(self.signing_key, nonce=self.nonce),
                    "access_token": "initial-google-access",
                    "refresh_token": PROVIDER_REFRESH_TOKEN,
                    "scope": self.scopes,
                    "expires_in": self.expires_in,
                    "token_type": "Bearer",
                },
            )
        if request.url.path == "/oauth2/v3/certs":
            return httpx.Response(200, json=jwks(self.signing_key))
        assert request.headers["authorization"] in {
            "Bearer initial-google-access",
            "Bearer updated-google-access",
        }
        if self.reject_access or (
            self.reject_initial_access
            and request.headers["authorization"] == "Bearer initial-google-access"
        ):
            return httpx.Response(401)
        if request.url.path.endswith("/events"):
            calendar_id = request.url.path.split("/")[-2]
            self.event_requests.append(calendar_id)
            if calendar_id == self.failed_calendar:
                return httpx.Response(503)
            return httpx.Response(200, json={"items": self.event_pages.get(calendar_id, [])})
        assert request.url.path == "/calendar/v3/users/me/calendarList"
        cursor = request.url.params.get("pageToken")
        self.pages.append(cursor)
        if cursor is None:
            return httpx.Response(
                200,
                json={
                    "nextPageToken": "next",
                    "items": [
                        {
                            "id": "work",
                            "summaryOverride": "Work calendar",
                            "timeZone": "Europe/Berlin",
                            "accessRole": "owner",
                            "primary": True,
                        }
                    ],
                },
            )
        assert cursor == "next"
        return httpx.Response(
            200,
            json={
                "items": [{"id": "personal", "summary": "Personal", "accessRole": "reader"}],
            },
        )


@pytest.fixture
async def google_api(auth_api: AuthAPI, signing_key):
    settings = auth_api.settings
    settings.google_calendar_oauth_client_id = "client-id"
    settings.google_calendar_oauth_client_secret = SecretStr("calendar-client-secret")
    settings.google_calendar_oauth_redirect_uri = f"http://test{OAUTH}/callback"
    settings.calendar_credentials_key = SecretStr(Fernet.generate_key().decode("ascii"))
    stub = GoogleStub(signing_key)

    async def provider():
        async with httpx.AsyncClient(transport=httpx.MockTransport(stub)) as client:
            yield client

    auth_api.app.dependency_overrides[get_oauth_http_client] = provider
    yield auth_api, stub
    keys = [key async for key in auth_api.redis.scan_iter("pd:calendar:oauth:*")]
    if keys:
        await auth_api.redis.delete(*keys)


async def authenticate(api: AuthAPI) -> tuple[str, dict[str, str]]:
    assert (await api.register()).status_code == 202
    verified = await api.verify(api.publisher.messages[-1][1])
    assert verified.status_code == 200
    token = verified.json()["access_token"]
    return token, {"Authorization": f"Bearer {token}"}


async def start_google(api: AuthAPI, stub: GoogleStub, headers: dict[str, str]) -> str:
    start = await api.client.post(f"{OAUTH}/start", headers=headers)
    assert start.status_code == 200, start.text
    assert start.headers["cache-control"] == "no-store"
    assert (
        "HttpOnly" in start.headers["set-cookie"] and "SameSite=lax" in start.headers["set-cookie"]
    )
    parameters = parse_qs(urlsplit(start.json()["authorization_url"]).query)
    assert set(parameters["scope"][0].split()) == {"openid", LIST_SCOPE, EVENTS_SCOPE}
    assert parameters["access_type"] == ["offline"] and parameters["code_challenge_method"] == [
        "S256"
    ]
    assert "select_account" in parameters["prompt"][0]
    stub.nonce = parameters["nonce"][0]
    return parameters["state"][0]


async def calendar_ticket(api: AuthAPI, state: str) -> str:
    callback = await api.client.get(
        f"{OAUTH}/callback", params={"state": state, "code": PROVIDER_CODE}
    )
    assert callback.status_code == 303, callback.text
    assert callback.headers["referrer-policy"] == "no-referrer"
    assert callback.headers["cache-control"] == "no-store"
    location = urlsplit(callback.headers["location"])
    assert location.path == "/settings" and not location.query
    assert PROVIDER_CODE not in callback.headers["location"]
    return parse_qs(location.fragment)["calendar_google_code"][0]


async def test_calendar_oauth_is_session_bound_and_keeps_tokens_server_side(google_api) -> None:
    api, stub = google_api
    token, headers = await authenticate(api)
    state = await start_google(api, stub, headers)
    ticket = await calendar_ticket(api, state)
    repeated = await api.client.get(
        f"{OAUTH}/callback", params={"state": state, "code": PROVIDER_CODE}
    )
    assert repeated.status_code == 400
    keys = await api.redis.keys("pd:calendar:oauth:*:exchange:*")
    assert len(keys) == 1
    assert PROVIDER_CODE.encode() not in await api.redis.get(keys[0])
    assert stub.exchanges == 0
    other = await api.client.post(
        "/api/v1/auth/login", data={"username": api.email, "password": "Valid123"}
    )
    assert other.status_code == 200
    refused = await api.client.post(
        f"{OAUTH}/complete",
        json={"code": ticket},
        headers={"Authorization": f"Bearer {other.json()['access_token']}"},
    )
    assert refused.status_code == 400 and stub.exchanges == 0

    complete = await api.client.post(f"{OAUTH}/complete", json={"code": ticket}, headers=headers)
    assert complete.status_code == 200, complete.text
    assert complete.json() == {"provider": "google", "status": "connected"}
    assert stub.exchanges == 1
    user_id = decode_access_token(token, api.settings).sub
    async with api.app.state.sessionmaker() as session, session.begin():
        repository = CalendarRepository(session, api.settings.calendar_credentials_key)
        stored = await repository.credentials(user_id, "google")
        assert stored is not None and stored["refresh_token"] == SecretStr(PROVIDER_REFRESH_TOKEN)
        assert (
            await session.scalar(
                select(ExternalIdentity.id).where(ExternalIdentity.user_id == user_id)
            )
            is None
        )
        ciphertext = await session.scalar(
            select(CalendarConnection.encrypted_credentials).where(
                CalendarConnection.user_id == user_id
            )
        )
        assert ciphertext is not None and PROVIDER_REFRESH_TOKEN.encode() not in ciphertext
    stub.reject_initial_access = True
    listed = await api.client.get(f"{BASE}/google/calendars", headers=headers)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == ["work", "personal"]
    assert listed.json()[0]["name"] == "Work calendar" and stub.pages == [None, "next"]
    assert stub.refreshes == 1
    assert (await api.client.delete(f"{BASE}/google", headers=headers)).status_code == 204
    assert (await api.client.get(BASE, headers=headers)).json() == [
        {"provider": "google", "status": "disconnected"},
        {"provider": "yandex", "status": "disconnected"},
    ]


async def test_manual_import_updates_selected_period_only_after_all_reads_succeed(google_api):
    api, stub = google_api
    token, headers = await authenticate(api)
    ticket = await calendar_ticket(api, await start_google(api, stub, headers))
    complete = await api.client.post(f"{OAUTH}/complete", json={"code": ticket}, headers=headers)
    assert complete.status_code == 200
    user_id = decode_access_token(token, api.settings).sub
    async with api.app.state.sessionmaker() as session, session.begin():
        session.add(UserProfile(user_id=user_id, timezone="Asia/Yekaterinburg"))

    def meeting(event_id: str, day: int, hour: int) -> dict:
        return {
            "id": event_id,
            "start": {"dateTime": f"2026-12-{day}T{hour:02}:00:00+05:00"},
            "end": {"dateTime": f"2026-12-{day}T{hour:02}:30:00+05:00"},
        }

    async def stored():
        async with api.app.state.sessionmaker() as session, session.begin():
            connection = await session.scalar(
                select(CalendarConnection).where(CalendarConnection.user_id == user_id)
            )
            assert connection is not None
            rows = await session.scalars(
                select(ImportedCalendarEvent).where(
                    ImportedCalendarEvent.connection_id == connection.id
                )
            )
            return connection.last_imported_at, {event.event_id: event for event in rows}

    path = f"{BASE}/google/import"
    body = {"calendar_ids": ["work", "personal"], "from": "2026-12-17", "to": "2026-12-18"}
    stub.event_pages = {
        "work": [meeting("meeting", 17, 14), meeting("cancelled", 17, 1), meeting("later", 18, 14)],
        "personal": [meeting("personal-meeting", 17, 14)],
    }
    unauthorized = await api.client.post(
        path, json=body | {"calendar_ids": ["work", "unknown"]}, headers=headers
    )
    assert unauthorized.status_code == 404 and stub.event_requests == []
    initial = await api.client.post(path, json=body, headers=headers)
    assert initial.status_code == 200, initial.text
    assert initial.json()["events_upserted"] == 4
    stamp, before = await stored()
    assert stamp is not None
    day = body | {"to": "2026-12-17"}
    stub.event_pages["work"] = [meeting("meeting", 17, 16)]
    stub.failed_calendar = "personal"
    failed = await api.client.post(path, json=day, headers=headers)
    assert failed.status_code == 503
    failed_stamp, after = await stored()
    assert failed_stamp == stamp and set(after) == set(before)
    assert after["meeting"].start_at == before["meeting"].start_at
    updated = await api.client.post(path, json=day | {"calendar_ids": ["work"]}, headers=headers)
    assert updated.status_code == 200, updated.text
    assert updated.json() | {"imported_at": None} == {
        "provider": "google",
        "imported_at": None,
        "events_received": 1,
        "events_upserted": 1,
        "events_removed": 1,
    }
    _, after = await stored()
    assert set(after) == {"meeting", "later", "personal-meeting"}
    assert after["meeting"].id == before["meeting"].id
    assert after["meeting"].start_at == datetime(2026, 12, 17, 11, tzinfo=UTC)
    repeated = await api.client.post(path, json=day | {"calendar_ids": ["work"]}, headers=headers)
    assert repeated.status_code == 200
    assert repeated.json()["events_upserted"] == repeated.json()["events_removed"] == 0


async def test_slow_import_cannot_write_after_another_import_commits(google_api) -> None:
    api, stub = google_api
    _, headers = await authenticate(api)
    ticket = await calendar_ticket(api, await start_google(api, stub, headers))
    complete = await api.client.post(f"{OAUTH}/complete", json={"code": ticket}, headers=headers)
    assert complete.status_code == 200
    first_read = asyncio.Event()
    release_first = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        response = stub(request)
        if request.url.path.endswith("/events") and not first_read.is_set():
            first_read.set()
            await release_first.wait()
        return response

    async def provider():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            yield client

    api.app.dependency_overrides[get_oauth_http_client] = provider
    body = {"calendar_ids": ["work"], "from": "2026-12-17", "to": "2026-12-17"}
    path = f"{BASE}/google/import"
    slow = asyncio.create_task(api.client.post(path, json=body, headers=headers))
    try:
        await asyncio.wait_for(first_read.wait(), timeout=5)
        fast = await asyncio.wait_for(api.client.post(path, json=body, headers=headers), timeout=5)
        assert fast.status_code == 200, fast.text
    finally:
        release_first.set()
        rejected = await asyncio.wait_for(slow, timeout=5)
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "CALENDAR_IMPORT_CONFLICT"


async def test_calendar_refresh_serializes_and_marks_revoked_access(google_api) -> None:
    api, stub = google_api
    _, headers = await authenticate(api)
    stub.expires_in = 1
    ticket = await calendar_ticket(api, await start_google(api, stub, headers))
    complete = await api.client.post(f"{OAUTH}/complete", json={"code": ticket}, headers=headers)
    assert complete.status_code == 200, complete.text
    results = await asyncio.gather(
        api.client.get(f"{BASE}/google/calendars", headers=headers),
        api.client.get(f"{BASE}/google/calendars", headers=headers),
    )
    assert all(result.status_code == 200 for result in results) and stub.refreshes == 1
    stub.reject_access = stub.revoke_refresh = True
    denied = await api.client.get(f"{BASE}/google/calendars", headers=headers)
    assert (
        denied.status_code == 409
        and denied.json()["error"]["code"] == "CALENDAR_RECONNECT_REQUIRED"
    )
    assert stub.refreshes == 2
    assert (await api.client.get(BASE, headers=headers)).json() == [
        {"provider": "google", "status": "needs_reconnect"},
        {"provider": "yandex", "status": "disconnected"},
    ]


async def test_calendar_oauth_requires_both_read_permissions(google_api) -> None:
    api, stub = google_api
    _, headers = await authenticate(api)
    stub.scopes = f"openid {LIST_SCOPE}"
    ticket = await calendar_ticket(api, await start_google(api, stub, headers))
    incomplete = await api.client.post(f"{OAUTH}/complete", json={"code": ticket}, headers=headers)
    assert incomplete.status_code == 403
    assert incomplete.json()["error"]["code"] == "CALENDAR_SCOPE_REQUIRED"
    assert (await api.client.get(BASE, headers=headers)).json() == [
        {"provider": "google", "status": "disconnected"},
        {"provider": "yandex", "status": "disconnected"},
    ]
