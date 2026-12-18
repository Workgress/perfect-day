from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.calendar_integrations.models import CalendarProvider
from app.modules.schedule.calendar_schemas import MAX_CALENDAR_PERIOD_DAYS
from app.modules.tasks.schemas import TaskDate

CalendarId = Annotated[str, Field(min_length=1, max_length=1024)]


class CalendarImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    calendar_ids: Annotated[list[CalendarId], Field(min_length=1, max_length=10)]
    from_date: TaskDate = Field(alias="from", description="Первая локальная дата, включительно")
    to_date: TaskDate = Field(alias="to", description="Последняя локальная дата, включительно")

    @model_validator(mode="after")
    def validate_selection(self) -> "CalendarImportRequest":
        if not 1 <= (self.to_date - self.from_date).days + 1 <= MAX_CALENDAR_PERIOD_DAYS:
            raise ValueError(f"Период должен содержать от 1 до {MAX_CALENDAR_PERIOD_DAYS} дней")
        if len(set(self.calendar_ids)) != len(self.calendar_ids):
            raise ValueError("Выберите каждый календарь один раз")
        return self


class CalendarImportResult(BaseModel):
    provider: CalendarProvider
    imported_at: datetime
    events_received: int
    events_upserted: int
    events_removed: int
