from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictInt, field_validator, model_validator

from app.core.time import parse_timezone
from app.modules.schedule.read_models import (
    ExternalCalendarEvent,
    ReadModel,
    ReadTimestamp,
    ScheduleReadResult,
)
from app.modules.tasks.schemas import TaskDate, TaskQuery

MAX_CALENDAR_PERIOD_DAYS = 42
CalendarMinutes = Annotated[StrictInt, Field(ge=0)]


class CalendarPeriodQuery(TaskQuery):
    from_date: TaskDate = Field(alias="from", description="Первая локальная дата, включительно")
    to_date: TaskDate = Field(alias="to", description="Последняя локальная дата, включительно")
    detail: Literal["summary", "full"] = "summary"

    @model_validator(mode="after")
    def validate_period(self) -> "CalendarPeriodQuery":
        length = (self.to_date - self.from_date).days + 1
        if not 1 <= length <= MAX_CALENDAR_PERIOD_DAYS:
            raise ValueError("Период должен содержать от 1 до 42 календарных дней")
        return self


class CalendarInterval(ReadModel):
    start_at: ReadTimestamp = Field(description="Начало включительно, UTC")
    end_at: ReadTimestamp = Field(description="Конец исключительно, UTC")

    @model_validator(mode="after")
    def validate_interval(self) -> "CalendarInterval":
        if self.end_at <= self.start_at:
            raise ValueError("Конец интервала должен быть позже начала")
        return self


class CalendarOccupancy(ReadModel):
    capacity_min: CalendarMinutes = Field(
        description="Доступное время внутри рабочих окон, за вычетом сна, обеда и перерывов"
    )
    busy_min: CalendarMinutes = Field(
        description="Общая занятость задачами и внешними событиями в доступных интервалах"
    )
    free_min: CalendarMinutes = Field(description="capacity_min минус busy_min")
    load_factor: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] | None = Field(
        description="busy_min / capacity_min; null при нулевой ёмкости"
    )

    @model_validator(mode="after")
    def validate_totals(self) -> "CalendarOccupancy":
        if self.busy_min + self.free_min != self.capacity_min:
            raise ValueError("Занятое и свободное время должны составлять доступную ёмкость")
        expected = self.busy_min / self.capacity_min if self.capacity_min else None
        if (expected is None) != (self.load_factor is None):
            raise ValueError("Загрузка неизвестна только при нулевой ёмкости")
        if (
            expected is not None
            and self.load_factor is not None
            and abs(self.load_factor - expected) > 0.000001
        ):
            raise ValueError("Загрузка должна соответствовать занятому времени и ёмкости")
        return self


class CalendarScheduleReference(ReadModel):
    id: UUID
    version: Annotated[StrictInt, Field(ge=1)]
    timezone: str = Field(description="Часовой пояс сохранённой версии расписания")

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        parse_timezone(value)
        return value


class CalendarDaySummary(ReadModel):
    date: TaskDate = Field(description="Локальная planned_date сохранённого плана")
    status: Literal["saved", "missing"]
    schedule_ref: CalendarScheduleReference | None
    occupancy: CalendarOccupancy | None = Field(
        description="null при отсутствии плана; отсутствие плана не означает свободный день"
    )

    @model_validator(mode="after")
    def validate_presence(self) -> "CalendarDaySummary":
        if self.status == "missing":
            if self.schedule_ref is not None or self.occupancy is not None:
                raise ValueError("День без плана не содержит версии и расчётов занятости")
        elif self.schedule_ref is None or self.occupancy is None:
            raise ValueError("Сохранённый день должен содержать версию и расчёты занятости")
        return self


class CalendarDayDetails(CalendarDaySummary):
    schedule: ScheduleReadResult | None
    external_events: tuple[ExternalCalendarEvent, ...] = Field(
        default=(), exclude_if=lambda events: not events
    )
    free_windows: tuple[CalendarInterval, ...] | None = Field(
        description="Упорядоченные непересекающиеся окна; null без плана, [] без свободного времени"
    )

    @model_validator(mode="after")
    def validate_details(self) -> "CalendarDayDetails":
        if self.status == "missing":
            if self.schedule is not None or self.free_windows is not None:
                raise ValueError("День без плана не содержит расписания и свободных окон")
        else:
            if self.schedule is None or self.free_windows is None:
                raise ValueError("Подробный день должен содержать расписание и свободные окна")
            reference = CalendarScheduleReference(
                id=self.schedule.id,
                version=self.schedule.version,
                timezone=self.schedule.timezone,
            )
            if reference != self.schedule_ref or self.schedule.planned_date != self.date:
                raise ValueError("Расписание должно соответствовать дате и сохранённой версии")
            for previous, current in zip(self.free_windows, self.free_windows[1:], strict=False):
                if previous.end_at >= current.start_at:
                    raise ValueError("Свободные окна должны быть упорядочены и объединены")
        return self


class CalendarPeriodBase[Day: CalendarDaySummary](ReadModel):
    from_date: TaskDate
    to_date: TaskDate
    timezone: str = Field(
        description="Текущий пояс профиля; пояс каждой версии указан в schedule_ref"
    )
    days: tuple[Day, ...]
    saved_days: Annotated[StrictInt, Field(ge=0)]
    missing_days: Annotated[StrictInt, Field(ge=0)]
    occupancy: CalendarOccupancy | None = Field(
        description="Итог только сохранённых дней; null, если сохранённых дней нет"
    )

    @model_validator(mode="after")
    def validate_period(self) -> "CalendarPeriodBase[Day]":
        parse_timezone(self.timezone)
        CalendarPeriodQuery.model_validate({"from": self.from_date, "to": self.to_date})
        length = (self.to_date - self.from_date).days + 1
        if tuple(day.date for day in self.days) != tuple(
            self.from_date + timedelta(days=index) for index in range(length)
        ):
            raise ValueError("Ответ должен содержать каждый день периода по порядку")
        saved = sum(day.status == "saved" for day in self.days)
        if self.saved_days != saved or self.missing_days != length - saved:
            raise ValueError("Полнота периода должна соответствовать сохранённым дням")
        if (self.occupancy is None) != (saved == 0):
            raise ValueError("Итоги отсутствуют только для периода без сохранённых дней")
        if self.occupancy is not None:
            for field in ("capacity_min", "busy_min", "free_min"):
                total = sum(
                    getattr(day.occupancy, field) for day in self.days if day.occupancy is not None
                )
                if getattr(self.occupancy, field) != total:
                    raise ValueError("Итоги периода должны равняться сумме сохранённых дней")
        return self


class CalendarPeriodSummary(CalendarPeriodBase[CalendarDaySummary]):
    detail: Literal["summary"]


class CalendarPeriodDetails(CalendarPeriodBase[CalendarDayDetails]):
    detail: Literal["full"]


CalendarPeriodResult = Annotated[
    CalendarPeriodSummary | CalendarPeriodDetails, Field(discriminator="detail")
]
