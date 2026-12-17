"""Normalize CalDAV iCalendar resources into importable occurrences."""

from collections.abc import Iterator
from datetime import date, datetime
from zoneinfo import ZoneInfo

import recurring_ical_events
from icalendar import Calendar, Event

from app.core.time import to_utc
from app.modules.calendar_integrations.repository import CalendarEventData

MAX_OCCURRENCES = 10_000


def _absolute(moment: datetime, zone: ZoneInfo) -> datetime:
    if moment.utcoffset() is None:
        moment = moment.replace(tzinfo=zone)
    return to_utc(moment)


def _components(
    calendar: Calendar, events: list[Event], report_start: datetime, report_end: datetime
) -> Iterator[tuple[Event, bool]]:
    recurring = {
        str(event.get("UID"))
        for event in events
        if any(prop in event for prop in ("RRULE", "RDATE", "RECURRENCE-ID"))
    }
    if not any("RRULE" in event or "RDATE" in event for event in events):
        yield from ((event, "RECURRENCE-ID" in event) for event in events)
        return
    for event in events:
        if str(event.get("STATUS", "")).upper() == "CANCELLED" and "DTSTART" not in event:
            if "RECURRENCE-ID" not in event:
                # A cancelled master without dates no longer defines a series.
                calendar.subcomponents.remove(event)
                continue
            event.start = event.RECURRENCE_ID
    pages = recurring_ical_events.of(calendar).paginate(
        128, earliest_end=report_start, latest_start=report_end
    )
    for page in pages:
        for component in page:
            if isinstance(component, Event):
                yield component, str(component.get("UID")) in recurring


def read_ical_events(
    data: str,
    calendar_id: str,
    zone: ZoneInfo,
    from_date: date,
    to_date: date,
    lower: datetime,
    upper: datetime,
    report_start: datetime,
    report_end: datetime,
) -> list[CalendarEventData]:
    calendar = Calendar.from_ical(data)
    if not isinstance(calendar, Calendar):
        raise ValueError("Expected VCALENDAR")
    events = [event for event in calendar.walk("VEVENT") if isinstance(event, Event)]
    result = []
    candidates = _components(calendar, events, report_start, report_end)
    for count, (event, recurring) in enumerate(candidates):
        if count >= MAX_OCCURRENCES:
            raise ValueError("Too many event occurrences")
        if str(event.get("STATUS", "")).upper() == "CANCELLED":
            continue
        uid = str(event.get("UID", "")).strip()
        if not uid:
            raise ValueError("Missing event UID")
        start, end = event.start, event.end
        recurrence_id = event.RECURRENCE_ID if recurring else None
        if recurring and recurrence_id is None:
            raise ValueError("Missing recurrence ID")
        if isinstance(recurrence_id, datetime) and recurrence_id.utcoffset() is not None:
            recurrence_id = to_utc(recurrence_id)
        start_at = end_at = None
        start_date = end_date = None
        if isinstance(start, datetime) and isinstance(end, datetime):
            start_at, end_at = _absolute(start, zone), _absolute(end, zone)
            if end_at < start_at:
                raise ValueError("Invalid timed event interval")
            if end_at == start_at or start_at >= upper or end_at <= lower:
                continue
        elif not isinstance(start, datetime) and not isinstance(end, datetime):
            if end <= start:
                raise ValueError("Invalid all-day event interval")
            if start > to_date or end <= from_date:
                continue
            start_date, end_date = start, end
        else:
            raise ValueError("Incompatible event date and time types")
        result.append(
            CalendarEventData(
                calendar_id=calendar_id,
                event_id=uid,
                title=str(event.get("SUMMARY", "")).strip() or "Событие Яндекс Календаря",
                is_busy=str(event.get("TRANSP", "")).upper() != "TRANSPARENT",
                occurrence_id=recurrence_id.isoformat() if recurrence_id is not None else None,
                start_at=start_at,
                end_at=end_at,
                start_date=start_date,
                end_date=end_date,
            )
        )
    return result
