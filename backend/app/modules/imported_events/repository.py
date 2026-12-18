"""Read normalized imported occupancy; callers own transactions and event ingestion."""

from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import local_day_bounds, parse_timezone
from app.modules.imported_events.models import ImportedEvent
from app.modules.planner.contracts import Interval


class ImportedEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def busy_intervals(self, user_id: UUID, window: Interval) -> tuple[Interval, ...]:
        rows = await self.session.execute(
            select(ImportedEvent.start_at, ImportedEvent.end_at)
            .where(
                ImportedEvent.user_id == user_id,
                ImportedEvent.is_busy.is_(True),
                ImportedEvent.is_cancelled.is_(False),
                ImportedEvent.start_at < window.end,
                ImportedEvent.end_at > window.start,
            )
            .order_by(ImportedEvent.start_at, ImportedEvent.end_at)
        )
        merged: list[Interval] = []
        for start, end in rows:
            interval = Interval(max(start, window.start), min(end, window.end))
            if merged and interval.start <= merged[-1].end:
                previous = merged.pop()
                interval = Interval(previous.start, max(previous.end, interval.end))
            merged.append(interval)
        return tuple(merged)

    async def busy_by_day(
        self, user_id: UUID, days: tuple[date, ...], timezone: str
    ) -> dict[date, tuple[Interval, ...]]:
        if not days:
            return {}
        tz = parse_timezone(timezone)
        bounds = {day: Interval(*local_day_bounds(day, tz)) for day in sorted(set(days))}
        window = Interval(
            min(item.start for item in bounds.values()), max(item.end for item in bounds.values())
        )
        # One query for the source day and all recommendation/transfer targets.
        intervals = await self.busy_intervals(user_id, window)
        return {
            day: tuple(
                Interval(max(item.start, bound.start), min(item.end, bound.end))
                for item in intervals
                if item.start < bound.end and item.end > bound.start
            )
            for day, bound in bounds.items()
        }
