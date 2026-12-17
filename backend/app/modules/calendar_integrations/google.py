"""Google Calendar OAuth and read-only API operations."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal
from urllib.parse import quote, urlencode

import httpx
import jwt
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictInt,
    field_validator,
)

from app.core.config import Settings
from app.core.errors import AppError
from app.core.time import local_day_bounds, local_time_candidates, parse_timezone, to_utc
from app.modules.auth.oauth_provider import GOOGLE_AUTHORIZE_URL, GOOGLE_TOKEN_URL, OAuthClient
from app.modules.calendar_integrations.google_oauth_state import GoogleCalendarExchange
from app.modules.calendar_integrations.repository import CalendarEventData
from app.modules.schedule.calendar_schemas import MAX_CALENDAR_PERIOD_DAYS

CALENDAR_API = "https://www.googleapis.com/calendar/v3"
LIST_SCOPE = "https://www.googleapis.com/auth/calendar.calendarlist.readonly"
EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events.readonly"
READABLE_ROLES = {"reader", "writer", "owner"}


def google_calendar_configured(settings: Settings) -> bool:
    return bool(
        settings.google_calendar_oauth_client_id
        and settings.google_calendar_oauth_client_secret
        and settings.google_calendar_oauth_redirect_uri
        and settings.calendar_credentials_key
    )


def reconnect_required() -> AppError:
    return AppError(409, "CALENDAR_RECONNECT_REQUIRED", "Переподключите Google Календарь.")


def _unavailable() -> AppError:
    return AppError(503, "CALENDAR_PROVIDER_UNAVAILABLE", "Google Календарь временно недоступен.")


def _invalid_response() -> AppError:
    return AppError(
        502, "CALENDAR_PROVIDER_RESPONSE_INVALID", "Некорректный ответ Google Календаря."
    )


class GoogleAccessRejected(Exception):
    def __init__(self, *, refresh: bool) -> None:
        self.refresh = refresh


class GoogleTokenReply(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    access_token: SecretStr
    refresh_token: SecretStr | None = None
    expires_in: StrictInt = Field(gt=0)
    scope: str | None = None
    token_type: str

    @field_validator("token_type")
    @classmethod
    def bearer_only(cls, value: str) -> str:
        if value.lower() != "bearer":
            raise ValueError("Invalid Google OAuth token type")
        return value


class GoogleCredentials(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    access_token: SecretStr = Field(min_length=1)
    refresh_token: SecretStr = Field(min_length=1)
    expires_at: AwareDatetime

    @field_validator("access_token", "refresh_token")
    @classmethod
    def validate_token(cls, value: SecretStr) -> SecretStr:
        if any(ord(char) < 33 or ord(char) > 126 for char in value.get_secret_value()):
            raise ValueError("Invalid Google OAuth token")
        return value

    def storage(self) -> dict[str, SecretStr]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": SecretStr(self.expires_at.isoformat()),
        }

    @classmethod
    def from_storage(cls, values: dict[str, SecretStr]) -> "GoogleCredentials":
        try:
            return cls.model_validate(
                {name: value.get_secret_value() for name, value in values.items()}
            )
        except ValueError:
            raise reconnect_required() from None


class GoogleCalendarSummary(BaseModel):
    id: str
    name: str
    timezone: str | None
    is_primary: bool


@dataclass(frozen=True, slots=True)
class GoogleCalendarClient:
    oauth: OAuthClient
    http: httpx.AsyncClient

    @classmethod
    def configured(cls, settings: Settings, http: httpx.AsyncClient) -> "GoogleCalendarClient":
        if not google_calendar_configured(settings):
            raise AppError(
                503,
                "CALENDAR_INTEGRATION_UNAVAILABLE",
                "Подключение Google Календаря не настроено.",
            )
        return cls(
            OAuthClient(
                "google",
                settings.google_calendar_oauth_client_id,
                settings.google_calendar_oauth_client_secret.get_secret_value(),
                str(settings.google_calendar_oauth_redirect_uri),
            ),
            http,
        )

    def authorization_url(self, state: str, verifier: str, nonce: str) -> str:
        params = self.oauth.authorization_code_parameters(state, verifier)
        params.update(
            scope=f"openid {LIST_SCOPE} {EVENTS_SCOPE}",
            nonce=nonce,
            access_type="offline",
            prompt="consent select_account",
        )
        return f"{GOOGLE_AUTHORIZE_URL}?{urlencode(params)}"

    async def exchange(
        self, exchange: GoogleCalendarExchange, now: datetime
    ) -> tuple[str, GoogleCredentials]:
        reply = await self._token(
            "exchange",
            {
                "grant_type": "authorization_code",
                "code": exchange.code.get_secret_value(),
                "redirect_uri": self.oauth.redirect_uri,
                "code_verifier": exchange.verifier.get_secret_value(),
            },
        )
        try:
            identity = await self.oauth.google_identity(
                reply, exchange.nonce.get_secret_value(), self.http
            )
        except AppError as exc:
            raise (_unavailable() if exc.status_code >= 500 else _invalid_response()) from None
        except httpx.HTTPError:
            raise _unavailable() from None
        except (ValueError, KeyError, TypeError, jwt.PyJWTError):
            raise _invalid_response() from None
        return identity.subject, self._credentials(reply, now)

    async def refresh(self, previous: GoogleCredentials, now: datetime) -> GoogleCredentials:
        reply = await self._token(
            "refresh",
            {
                "grant_type": "refresh_token",
                "refresh_token": previous.refresh_token.get_secret_value(),
            },
        )
        return self._credentials(reply, now, previous.refresh_token)

    @staticmethod
    def _credentials(
        body: dict[str, Any], now: datetime, previous_refresh: SecretStr | None = None
    ) -> GoogleCredentials:
        try:
            reply = GoogleTokenReply.model_validate(body)
            expires_at = now + timedelta(seconds=reply.expires_in)
        except (ValueError, OverflowError):
            raise _invalid_response() from None
        if (previous_refresh is None or reply.scope is not None) and not {
            LIST_SCOPE,
            EVENTS_SCOPE,
        }.issubset((reply.scope or "").split()):
            if previous_refresh is not None:
                raise reconnect_required()
            raise AppError(
                403, "CALENDAR_SCOPE_REQUIRED", "Разрешите чтение календарей и событий в Google."
            )
        refresh_token = reply.refresh_token or previous_refresh
        if refresh_token is None:
            raise AppError(
                409, "CALENDAR_OFFLINE_ACCESS_REQUIRED", "Подключите Google Календарь повторно."
            )
        try:
            return GoogleCredentials(
                access_token=reply.access_token, refresh_token=refresh_token, expires_at=expires_at
            )
        except ValueError:
            raise _invalid_response() from None

    async def _token(
        self, action: Literal["exchange", "refresh"], data: dict[str, str]
    ) -> dict[str, Any]:
        response = await self._request(
            "POST",
            GOOGLE_TOKEN_URL,
            data={
                **data,
                "client_id": self.oauth.client_id,
                "client_secret": self.oauth.client_secret,
            },
        )
        body = self._body(response)
        if response.status_code == 400 and body.get("error") == "invalid_grant":
            if action == "refresh":
                raise reconnect_required()
            raise AppError(
                400,
                "CALENDAR_OAUTH_OPERATION_INVALID",
                "Начните подключение Google Календаря заново.",
            )
        if response.status_code != 200 or "error" in body:
            raise _invalid_response()
        return body

    async def calendars(self, access: SecretStr) -> list[GoogleCalendarSummary]:
        calendars = []
        async for item in self._items(
            access, "/users/me/calendarList", {"minAccessRole": "reader", "maxResults": "250"}
        ):
            role = item.get("accessRole")
            if (
                item.get("deleted") is True
                or not isinstance(role, str)
                or role not in READABLE_ROLES
            ):
                continue
            calendar_id = _nonempty(item.get("id"))
            name = item.get("summaryOverride") or item.get("summary") or calendar_id
            timezone = item.get("timeZone")
            try:
                if timezone is not None:
                    parse_timezone(_nonempty(timezone))
                calendars.append(
                    GoogleCalendarSummary(
                        id=calendar_id,
                        name=name,
                        timezone=timezone,
                        is_primary=item.get("primary") is True,
                    )
                )
            except ValueError:
                raise _invalid_response() from None
        return calendars

    async def events(
        self,
        access: SecretStr,
        calendar: GoogleCalendarSummary,
        from_date: date,
        to_date: date,
        timezone: str,
    ) -> list[CalendarEventData]:
        if not 1 <= (to_date - from_date).days + 1 <= MAX_CALENDAR_PERIOD_DAYS:
            raise AppError(422, "VALIDATION_ERROR", "Выберите период не длиннее 42 дней.")
        if not calendar.id or calendar.id in {".", ".."}:
            raise AppError(422, "VALIDATION_ERROR", "Укажите календарь из списка.")
        try:
            zone = parse_timezone(timezone)
            lower, _ = local_day_bounds(from_date, zone)
            _, upper = local_day_bounds(to_date, zone)
            if calendar.timezone:
                calendar_zone = parse_timezone(calendar.timezone)
                provider_lower, _ = local_day_bounds(from_date, calendar_zone)
                _, provider_upper = local_day_bounds(to_date, calendar_zone)
            else:
                # The provider also filters by its own calendar dates for all-day events.
                provider_lower, provider_upper = (
                    lower - timedelta(days=2),
                    upper + timedelta(days=2),
                )
        except (ValueError, OverflowError):
            raise AppError(422, "VALIDATION_ERROR", "Выберите допустимые даты импорта.") from None
        parameters = {
            "timeMin": min(lower, provider_lower).isoformat(),
            "timeMax": max(upper, provider_upper).isoformat(),
            "singleEvents": "true",
            "showDeleted": "false",
            "timeZone": "UTC",
            "maxResults": "250",
        }
        events = []
        async for item in self._items(
            access, f"/calendars/{quote(calendar.id, safe='')}/events", parameters
        ):
            if item.get("status") == "cancelled":
                continue
            event = _event(calendar, item)
            if event.start_date is not None and event.end_date is not None:
                if event.start_date <= to_date and event.end_date > from_date:
                    events.append(event)
            elif (
                event.start_at is not None
                and event.end_at is not None
                and event.start_at < upper
                and event.end_at > lower
            ):
                events.append(event)
        return events

    async def _items(
        self, access: SecretStr, path: str, parameters: dict[str, str]
    ) -> AsyncIterator[dict[str, Any]]:
        cursors: set[str] = set()
        params = parameters.copy()
        while True:
            response = await self._request(
                "GET",
                f"{CALENDAR_API}{path}",
                params=params,
                headers={"Authorization": f"Bearer {access.get_secret_value()}"},
            )
            if response.status_code == 401:
                raise GoogleAccessRejected(refresh=True)
            if response.status_code == 403:
                _forbidden(self._body(response))
            if response.status_code == 404:
                raise AppError(404, "CALENDAR_NOT_FOUND", "Google Календарь не найден.")
            if response.status_code != 200:
                raise _invalid_response()
            body = self._body(response)
            items = body.get("items", [])
            if not isinstance(items, list):
                raise _invalid_response()
            for item in items:
                if not isinstance(item, dict):
                    raise _invalid_response()
                yield item
            cursor = body.get("nextPageToken")
            if cursor is None:
                return
            if not isinstance(cursor, str) or not cursor or cursor in cursors:
                raise _invalid_response()
            cursors.add(cursor)
            params["pageToken"] = cursor

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self.http.request(method, url, follow_redirects=False, **kwargs)
        except httpx.HTTPError:
            raise _unavailable() from None
        if response.status_code == 429 or response.status_code >= 500:
            raise _unavailable()
        return response

    @staticmethod
    def _body(response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError:
            raise _invalid_response() from None
        if not isinstance(data, dict):
            raise _invalid_response()
        return data


def _forbidden(body: dict[str, Any]) -> None:
    error = body.get("error")
    reasons: set[str] = set()
    if isinstance(error, dict):
        for key in ("errors", "details"):
            entries = error.get(key)
            if isinstance(entries, list):
                reasons.update(
                    str(entry.get("reason")) for entry in entries if isinstance(entry, dict)
                )
    if reasons & {"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"}:
        raise _unavailable()
    if reasons & {"insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}:
        raise GoogleAccessRejected(refresh=False)
    raise AppError(403, "CALENDAR_ACCESS_DENIED", "Google не разрешил чтение этого календаря.")


def _nonempty(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise _invalid_response()
    return value


def _event_endpoint(value: Any, timezone: str | None) -> date | datetime:
    if not isinstance(value, dict):
        raise _invalid_response()
    if ("date" in value) == ("dateTime" in value):
        raise _invalid_response()
    if "date" in value:
        return date.fromisoformat(_nonempty(value["date"]))
    timestamp = _nonempty(value["dateTime"])
    if "T" not in timestamp:
        raise _invalid_response()
    instant = datetime.fromisoformat(timestamp)
    if instant.utcoffset() is not None:
        return to_utc(instant)
    zone = _nonempty(value.get("timeZone", timezone))
    candidates = local_time_candidates(instant, parse_timezone(zone))
    if len(candidates) != 1:
        raise _invalid_response()
    return candidates[0]


def _event(calendar: GoogleCalendarSummary, item: dict[str, Any]) -> CalendarEventData:
    try:
        start = _event_endpoint(item.get("start"), calendar.timezone)
        end = _event_endpoint(item.get("end"), calendar.timezone)
        if type(start) is not type(end) or start >= end:
            raise _invalid_response()
        source_id = _nonempty(item.get("id"))
        occurrence_id = None
        if "recurringEventId" in item:
            source_id = _nonempty(item.get("recurringEventId"))
            occurrence_id = _event_endpoint(
                item.get("originalStartTime"), calendar.timezone
            ).isoformat()
    except (ValueError, OverflowError):
        raise _invalid_response() from None
    title = item.get("summary")
    return CalendarEventData(
        calendar_id=calendar.id,
        event_id=source_id,
        occurrence_id=occurrence_id,
        title=title if isinstance(title, str) and title.strip() else "Событие Google Calendar",
        is_busy=item.get("transparency") != "transparent",
        start_at=start if isinstance(start, datetime) else None,
        end_at=end if isinstance(end, datetime) else None,
        start_date=start if not isinstance(start, datetime) else None,
        end_date=end if not isinstance(end, datetime) else None,
    )
