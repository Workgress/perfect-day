"""Read-only CalDAV transport for Yandex Calendar."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import urljoin
from xml.etree.ElementTree import Element, ParseError

import httpx
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring
from icalendar import Calendar
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from app.core.errors import AppError
from app.core.time import local_day_bounds, parse_timezone
from app.modules.calendar_integrations.ical_events import read_ical_events
from app.modules.calendar_integrations.repository import CalendarEventData
from app.modules.schedule.calendar_schemas import MAX_CALENDAR_PERIOD_DAYS

ORIGIN = "https://caldav.yandex.ru/"
DAV = "{DAV:}"
CALDAV = "{urn:ietf:params:xml:ns:caldav}"
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
PRINCIPAL = '<d:propfind xmlns:d="DAV:"><d:prop><d:current-user-principal/></d:prop></d:propfind>'
HOME = """
<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop><c:calendar-home-set/></d:prop>
</d:propfind>
""".strip()
CALENDARS = """
<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop>
    <d:resourcetype/><d:displayname/><c:supported-calendar-component-set/><c:calendar-timezone/>
  </d:prop>
</d:propfind>
""".strip()


class YandexCredentials(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    login: str = Field(min_length=1, max_length=255)
    app_password: SecretStr = Field(min_length=1, max_length=256)

    @field_validator("login", mode="before")
    @classmethod
    def strip_login(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("login")
    @classmethod
    def basic_auth_login(cls, value: str) -> str:
        if ":" in value or any(char.isspace() or not char.isprintable() for char in value):
            raise ValueError("Укажите логин Яндекса без пробелов.")
        return value

    def storage(self) -> dict[str, SecretStr]:
        return {"login": SecretStr(self.login), "app_password": self.app_password}


class YandexCalendarSummary(BaseModel):
    id: str
    name: str
    timezone: str | None


def invalid_response() -> AppError:
    return AppError(
        502, "CALENDAR_PROVIDER_RESPONSE_INVALID", "Некорректный ответ Яндекс Календаря."
    )


def _resource(href: str, base: str = ORIGIN) -> str:
    if not href or any(not char.isprintable() for char in href):
        raise invalid_response()
    try:
        url = httpx.URL(urljoin(base, href))
    except (ValueError, httpx.InvalidURL):
        raise invalid_response() from None
    if (
        url.scheme != "https"
        or url.host != "caldav.yandex.ru"
        or (url.port not in {None, 443} or url.userinfo or url.query or url.fragment)
    ):
        raise invalid_response()
    return str(url)


def _ok(status: str | None) -> bool:
    parts = (status or "").split()
    return len(parts) >= 2 and parts[1] == "200"


def _properties(response: Element) -> dict[str, Element]:
    direct_status = response.findtext(f"{DAV}status")
    if direct_status is not None and not _ok(direct_status):
        raise invalid_response()
    return {
        prop.tag: prop
        for propstat in response.findall(f"{DAV}propstat")
        if _ok(propstat.findtext(f"{DAV}status"))
        for prop in propstat.findall(f"{DAV}prop/*")
    }


def _calendar_zone(prop: Element | None) -> str | None:
    if prop is None or not prop.text:
        return None
    value = prop.text.strip()
    try:
        if value.startswith("BEGIN:"):
            timezone = next(iter(Calendar.from_ical(value).walk("VTIMEZONE")), None)
            value = str(timezone.get("TZID", "")) if timezone is not None else ""
        return parse_timezone(value).key
    except (ValueError, TypeError):
        return None


@dataclass(frozen=True, slots=True)
class YandexCalendarClient:
    http: httpx.AsyncClient

    async def principal(self, credentials: YandexCredentials) -> str:
        result = await self._request(credentials, "PROPFIND", ORIGIN, PRINCIPAL, depth="0")
        return self._href(result, f"{DAV}current-user-principal", ORIGIN)

    async def calendars(
        self, credentials: YandexCredentials, principal: str
    ) -> list[YandexCalendarSummary]:
        principal = _resource(principal)
        principal_result = await self._request(credentials, "PROPFIND", principal, HOME, depth="0")
        home = self._href(principal_result, f"{CALDAV}calendar-home-set", principal)
        rows = await self._request(credentials, "PROPFIND", home, CALENDARS, depth="1")
        calendars = {}
        for row in rows:
            props = _properties(row)
            resource_type = props.get(f"{DAV}resourcetype")
            if resource_type is None or resource_type.find(f"{CALDAV}calendar") is None:
                continue
            components = props.get(f"{CALDAV}supported-calendar-component-set")
            if components is not None and not any(
                item.get("name") == "VEVENT" for item in components.findall(f"{CALDAV}comp")
            ):
                continue
            href = row.findtext(f"{DAV}href")
            if not href:
                raise invalid_response()
            url = _resource(href, home)
            name = props.get(f"{DAV}displayname")
            calendars[url] = YandexCalendarSummary(
                id=url,
                name=(name.text if name is not None else None) or "Яндекс Календарь",
                timezone=_calendar_zone(props.get(f"{CALDAV}calendar-timezone")),
            )
        return list(calendars.values())

    async def events(
        self,
        credentials: YandexCredentials,
        calendar: YandexCalendarSummary,
        from_date: date,
        to_date: date,
        timezone: str,
    ) -> list[CalendarEventData]:
        if not 1 <= (to_date - from_date).days + 1 <= MAX_CALENDAR_PERIOD_DAYS:
            raise AppError(422, "VALIDATION_ERROR", "Выберите период не длиннее 42 дней.")
        try:
            zone = parse_timezone(timezone)
            calendar_zone = parse_timezone(calendar.timezone) if calendar.timezone else zone
            lower, _ = local_day_bounds(from_date, zone)
            _, upper = local_day_bounds(to_date, zone)
            if calendar.timezone:
                provider_lower, _ = local_day_bounds(from_date, calendar_zone)
                _, provider_upper = local_day_bounds(to_date, calendar_zone)
                report_start, report_end = min(lower, provider_lower), max(upper, provider_upper)
            else:
                report_start, report_end = lower - timedelta(days=2), upper + timedelta(days=2)
        except (ValueError, OverflowError):
            raise AppError(
                422, "VALIDATION_ERROR", "Укажите допустимые даты и часовой пояс."
            ) from None

        report = f"""
<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop><c:calendar-data/></d:prop>
  <c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">
    <c:time-range start="{_caldav_time(report_start)}" end="{_caldav_time(report_end)}"/>
  </c:comp-filter></c:comp-filter></c:filter>
</c:calendar-query>
""".strip()
        rows = await self._request(credentials, "REPORT", _resource(calendar.id), report, depth="1")
        events = []
        for row in rows:
            data = _properties(row).get(f"{CALDAV}calendar-data")
            if data is None or not data.text:
                raise invalid_response()
            try:
                events.extend(
                    read_ical_events(
                        data.text,
                        calendar.id,
                        calendar_zone,
                        from_date,
                        to_date,
                        lower,
                        upper,
                        report_start,
                        report_end,
                    )
                )
            except (ValueError, TypeError, KeyError, OverflowError, NotImplementedError):
                raise invalid_response() from None
        return events

    @staticmethod
    def _href(rows: list[Element], property_name: str, base: str) -> str:
        for row in rows:
            prop = _properties(row).get(property_name)
            href = prop.findtext(f"{DAV}href") if prop is not None else None
            if href:
                return _resource(href, base)
        raise invalid_response()

    async def _request(
        self, credentials: YandexCredentials, method: str, url: str, body: str, *, depth: str
    ) -> list[Element]:
        try:
            async with self.http.stream(
                method,
                _resource(url),
                follow_redirects=False,
                content=body.encode("utf-8"),
                headers={"Depth": depth, "Content-Type": "application/xml; charset=utf-8"},
                auth=httpx.BasicAuth(
                    credentials.login, credentials.app_password.get_secret_value()
                ),
            ) as response:
                if response.status_code == 401:
                    raise AppError(
                        409, "CALENDAR_RECONNECT_REQUIRED", "Переподключите Яндекс Календарь."
                    )
                if response.status_code == 403:
                    raise AppError(
                        403, "CALENDAR_ACCESS_DENIED", "Яндекс не разрешил чтение календаря."
                    )
                if response.status_code == 404:
                    raise AppError(404, "CALENDAR_NOT_FOUND", "Яндекс Календарь не найден.")
                if response.status_code == 429 or response.status_code >= 500:
                    raise self._unavailable()
                if response.status_code != 207:
                    raise invalid_response()
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(content) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise invalid_response()
                    content.extend(chunk)
        except httpx.HTTPError:
            raise self._unavailable() from None
        try:
            root: Element = fromstring(bytes(content), forbid_dtd=True)
        except (ParseError, DefusedXmlException, ValueError):
            raise invalid_response() from None
        if root.tag != f"{DAV}multistatus":
            raise invalid_response()
        return root.findall(f"{DAV}response")

    @staticmethod
    def _unavailable() -> AppError:
        return AppError(
            503, "CALENDAR_PROVIDER_UNAVAILABLE", "Яндекс Календарь временно недоступен."
        )


def _caldav_time(instant: datetime) -> str:
    return instant.strftime("%Y%m%dT%H%M%SZ")
