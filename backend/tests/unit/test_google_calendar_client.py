from datetime import UTC, date, datetime

import httpx
import pytest
from pydantic import SecretStr

from app.core.errors import AppError
from app.modules.auth.oauth_provider import OAuthClient
from app.modules.calendar_integrations.google import GoogleCalendarClient, GoogleCalendarSummary


async def test_google_lists_expanded_instances_filters_edges_and_paginates() -> None:
    queries = []
    day = date(2026, 3, 29)

    def handler(request: httpx.Request) -> httpx.Response:
        queries.append(request.url.params)
        assert request.url.raw_path.startswith(b"/calendar/v3/calendars/shared%2Fteam/events?")
        assert request.headers["authorization"] == "Bearer test-access"
        if request.url.params.get("pageToken") is not None:
            assert request.url.params["pageToken"] == "page-2"
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"id": "cancelled", "status": "cancelled"},
                        {
                            "id": "outside",
                            "start": {"date": "2026-03-30"},
                            "end": {"date": "2026-03-31"},
                        },
                        {
                            "id": "edge",
                            "start": {"dateTime": "2026-03-29T22:00:00Z"},
                            "end": {"dateTime": "2026-03-29T22:30:00Z"},
                        },
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "nextPageToken": "page-2",
                "items": [
                    {
                        "id": "instance",
                        "recurringEventId": "series",
                        "originalStartTime": {"dateTime": "2026-03-29T10:00:00+02:00"},
                        "start": {"dateTime": "2026-03-29T11:00:00+02:00"},
                        "end": {"dateTime": "2026-03-29T11:30:00+02:00"},
                        "summary": "Перенесённая встреча",
                    },
                    {
                        "id": "all-day",
                        "start": {"date": "2026-03-29"},
                        "end": {"date": "2026-03-30"},
                        "transparency": "transparent",
                    },
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = GoogleCalendarClient(OAuthClient("google", "id", "secret", "http://test"), http)
        calendar = GoogleCalendarSummary(
            id="shared/team", name="Team", timezone="America/New_York", is_primary=False
        )
        events = await client.events(SecretStr("test-access"), calendar, day, day, "Europe/Berlin")

    assert len(queries) == 2
    assert queries[0]["singleEvents"] == "true" and queries[0]["showDeleted"] == "false"
    assert queries[0]["timeMin"] == "2026-03-28T23:00:00+00:00"
    assert queries[0]["timeMax"] == "2026-03-30T04:00:00+00:00"
    timed, all_day = events
    assert timed.event_id == "series" and timed.occurrence_id == "2026-03-29T08:00:00+00:00"
    assert timed.start_at == datetime(2026, 3, 29, 9, tzinfo=UTC) and timed.is_busy
    assert all_day.start_date == day and all_day.end_date == date(2026, 3, 30)
    assert not all_day.is_busy and all_day.start_at is None


async def test_google_rejects_repeated_cursor_instead_of_returning_partial_results() -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"nextPageToken": "never-advances"})
        )
    ) as http:
        client = GoogleCalendarClient(OAuthClient("google", "id", "secret", "http://test"), http)
        with pytest.raises(AppError) as error:
            await client.calendars(SecretStr("test-access"))
    assert error.value.body.code == "CALENDAR_PROVIDER_RESPONSE_INVALID"
