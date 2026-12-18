from datetime import UTC, date, datetime
from xml.sax.saxutils import escape

import httpx
import pytest
from pydantic import SecretStr

from app.core.errors import AppError
from app.modules.calendar_integrations.yandex import (
    ORIGIN,
    YandexCalendarClient,
    YandexCalendarSummary,
    YandexCredentials,
)

PRINCIPAL = "/principals/users/owner@yandex.ru/"
HOME = "/calendars/owner@yandex.ru/"
CALENDAR = f"{HOME}work/"
CREDENTIALS = YandexCredentials(login="owner@yandex.ru", app_password=SecretStr("fixture-secret"))


def multistatus(*rows: str) -> httpx.Response:
    return httpx.Response(
        207,
        text=(
            '<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            + "".join(rows)
            + "</d:multistatus>"
        ),
    )


def row(path: str, properties: str) -> str:
    return (
        f"<d:response><d:href>{escape(path)}</d:href>"
        f"<d:propstat><d:prop>{properties}</d:prop>"
        "<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
    )


def discovery(request: httpx.Request) -> httpx.Response:
    assert request.method == "PROPFIND"
    if request.url.path == "/":
        assert request.headers["depth"] == "0"
        return multistatus(
            row(
                "/",
                f"<d:current-user-principal><d:href>{PRINCIPAL}</d:href></d:current-user-principal>",
            )
        )
    if request.url.path == PRINCIPAL:
        return multistatus(
            row(PRINCIPAL, f"<c:calendar-home-set><d:href>{HOME}</d:href></c:calendar-home-set>")
        )
    assert request.url.path == HOME and request.headers["depth"] == "1"
    return multistatus(
        row(HOME, "<d:resourcetype><d:collection/></d:resourcetype>"),
        row(
            CALENDAR,
            "<d:resourcetype><d:collection/><c:calendar/></d:resourcetype>"
            "<d:displayname>Работа</d:displayname>"
            "<c:calendar-timezone>Asia/Yekaterinburg</c:calendar-timezone>",
        ),
        row(
            f"{HOME}tasks/",
            "<d:resourcetype><c:calendar/></d:resourcetype>"
            '<c:supported-calendar-component-set><c:comp name="VTODO"/>'
            "</c:supported-calendar-component-set>",
        ),
    )


async def test_yandex_discovers_calendar_collections() -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(discovery)) as http:
        client = YandexCalendarClient(http)
        principal = await client.principal(CREDENTIALS)
        calendars = await client.calendars(CREDENTIALS, principal)
    assert principal == f"{ORIGIN.rstrip('/')}{PRINCIPAL}"
    assert calendars == [
        YandexCalendarSummary(
            id=f"{ORIGIN.rstrip('/')}{CALENDAR}", name="Работа", timezone="Asia/Yekaterinburg"
        )
    ]


async def test_yandex_does_not_send_credentials_to_another_host() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return multistatus(
            row(
                "/",
                "<d:current-user-principal><d:href>https://example.test/</d:href></d:current-user-principal>",
            )
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(AppError) as error:
            await YandexCalendarClient(http).principal(CREDENTIALS)
    assert error.value.body.code == "CALENDAR_PROVIDER_RESPONSE_INVALID"
    assert len(requests) == 1 and requests[0].url.host == "caldav.yandex.ru"


async def test_yandex_reads_moved_and_cancelled_occurrences_and_all_day_events() -> None:
    ical = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//CalDAV//EN
BEGIN:VEVENT
UID:meeting
DTSTAMP:20261201T000000Z
DTSTART;TZID=Asia/Yekaterinburg:20261217T140000
DTEND;TZID=Asia/Yekaterinburg:20261217T143000
RRULE:FREQ=DAILY;COUNT=4
EXDATE;TZID=Asia/Yekaterinburg:20261219T140000
SUMMARY:Ежедневная встреча
END:VEVENT
BEGIN:VEVENT
UID:meeting
DTSTAMP:20261201T000000Z
RECURRENCE-ID;TZID=Asia/Yekaterinburg:20261218T140000
DTSTART;TZID=Asia/Yekaterinburg:20261218T160000
DTEND;TZID=Asia/Yekaterinburg:20261218T163000
SUMMARY:Встреча перенесена
END:VEVENT
BEGIN:VEVENT
UID:meeting
DTSTAMP:20261201T000000Z
RECURRENCE-ID;TZID=Asia/Yekaterinburg:20261220T140000
STATUS:CANCELLED
END:VEVENT
BEGIN:VEVENT
UID:day-off
DTSTAMP:20261201T000000Z
DTSTART;VALUE=DATE:20261217
SUMMARY:Выходной
TRANSP:TRANSPARENT
END:VEVENT
END:VCALENDAR"""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "REPORT" and request.url.path == CALENDAR
        assert b'<c:time-range start="20261216T190000Z" end="20261221T000000Z"/>' in request.content
        return multistatus(
            row(f"{CALENDAR}events.ics", f"<c:calendar-data>{escape(ical)}</c:calendar-data>")
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        events = await YandexCalendarClient(http).events(
            CREDENTIALS,
            YandexCalendarSummary(
                id=f"{ORIGIN.rstrip('/')}{CALENDAR}", name="Работа", timezone="Asia/Yekaterinburg"
            ),
            date(2026, 12, 17),
            date(2026, 12, 20),
            "UTC",
        )
    recurring = {item.occurrence_id: item for item in events if item.event_id == "meeting"}
    assert set(recurring) == {"2026-12-17T09:00:00+00:00", "2026-12-18T09:00:00+00:00"}
    moved = recurring["2026-12-18T09:00:00+00:00"]
    assert moved.start_at == datetime(2026, 12, 18, 11, tzinfo=UTC)
    assert moved.title == "Встреча перенесена" and moved.is_busy
    all_day = next(item for item in events if item.event_id == "day-off")
    assert (all_day.start_date, all_day.end_date) == (date(2026, 12, 17), date(2026, 12, 18))
    assert all_day.occurrence_id is None and not all_day.is_busy
