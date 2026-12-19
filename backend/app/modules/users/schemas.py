import re
from datetime import date, datetime, time
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
)

from app.core.time import parse_timezone, to_utc
from app.modules.users.models import Chronotype, ChronotypeSource


def _local_time(value: Any) -> time:
    if isinstance(value, str):
        if not re.fullmatch(r"\d{2}:\d{2}(?::\d{2})?", value):
            raise ValueError("Укажите время в формате HH:MM или HH:MM:SS")
        value = time.fromisoformat(value)
    if not isinstance(value, time) or value.tzinfo is not None or value.microsecond:
        raise ValueError("Время должно быть без пояса, с точностью до секунды")
    return value


LocalTime = Annotated[time, BeforeValidator(_local_time)]
Weekday = Annotated[StrictInt, Field(ge=1, le=7)]
BreakDuration = Annotated[StrictInt, Field(ge=1, le=120)]
BreakAfter = Annotated[StrictInt, Field(ge=5, le=480)]
IntensityGap = Annotated[StrictInt, Field(ge=0, le=60)]
LunchDuration = Annotated[StrictInt, Field(ge=0, le=180)]
DisplayName = Annotated[str, Field(min_length=1, max_length=100)]


def _unique_work_days(value: list[int]) -> list[int]:
    if len(value) != len(set(value)):
        raise ValueError("Рабочие дни не должны повторяться")
    return sorted(value)


def _birth_date(value: Any) -> date:
    if isinstance(value, str):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("Укажите дату в формате YYYY-MM-DD")
        value = date.fromisoformat(value)
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError("Укажите дату без времени")
    return value


BirthDate = Annotated[date, BeforeValidator(_birth_date), Field(ge=date(1900, 1, 1))]


class ProfileFields(BaseModel):
    """Internal profile fields and defaults, separate from the public PATCH."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    display_name: DisplayName | None = None
    birth_date: BirthDate | None = None
    birth_time: LocalTime | None = time(12)
    birth_time_known: StrictBool = False
    birth_tz: str | None = "UTC"
    chronotype: Chronotype | None = None
    timezone: str = "UTC"
    wake_time: LocalTime = time(7)
    sleep_time: LocalTime = time(23)
    lunch_start: LocalTime = time(12)
    lunch_duration_min: LunchDuration = 60
    work_start: LocalTime = time(8)
    work_end: LocalTime = time(18)
    work_days: list[Weekday] = Field(default_factory=lambda: [1, 2, 3, 4, 5])
    short_break_duration_min: BreakDuration = 15
    long_break_duration_min: BreakDuration = 30
    short_break_after_min: BreakAfter = 90
    long_break_after_min: BreakAfter = 120
    intensity_gap_min: IntensityGap = 10

    @field_validator("display_name", mode="before")
    @classmethod
    def trim_name(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("timezone", "birth_tz")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        if value is not None:
            parse_timezone(value)
        return value

    @field_validator("work_days")
    @classmethod
    def unique_work_days(cls, value: list[int]) -> list[int]:
        return _unique_work_days(value)


def _minute_time(value: Any) -> time:
    if isinstance(value, str) and not re.fullmatch(r"\d{2}:\d{2}:00", value):
        raise ValueError("Укажите время в формате HH:mm:ss, секунды должны быть 00")
    parsed = _local_time(value)
    if parsed.second:
        raise ValueError("Секунды должны быть 00")
    return parsed


MinuteTime = Annotated[time, BeforeValidator(_minute_time)]


class ProfilePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: DisplayName | None = None
    birth_date: BirthDate | None = None
    birth_time: MinuteTime | None = None
    timezone: str = "UTC"
    chronotype: Chronotype | None = None
    work_start: MinuteTime = time(8)
    work_end: MinuteTime = time(18)
    sleep_time: MinuteTime = time(23)
    wake_time: MinuteTime = time(7)
    work_days: list[Weekday] = Field(default_factory=lambda: [1, 2, 3, 4, 5])
    lunch_start: MinuteTime = time(12)
    lunch_duration_min: LunchDuration = 60
    short_break_duration_min: BreakDuration = 15
    long_break_duration_min: BreakDuration = 30
    short_break_after_min: BreakAfter = 90
    long_break_after_min: BreakAfter = 120
    intensity_gap_min: IntensityGap = 10

    @field_validator("display_name", mode="before")
    @classmethod
    def trim_name(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("work_days")
    @classmethod
    def unique_work_days(cls, value: list[int]) -> list[int]:
        return _unique_work_days(value)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        parse_timezone(value)
        return value


class ProfileState(ProfileFields):
    """Internal service data, not an HTTP response model."""

    birth_at_utc: AwareDatetime | None
    chronotype_source: ChronotypeSource | None
    onboarding_completed_at: AwareDatetime | None
    updated_at: AwareDatetime

    @field_validator("birth_at_utc", "onboarding_completed_at", "updated_at")
    @classmethod
    def normalize_timestamp(cls, value: datetime | None) -> datetime | None:
        return to_utc(value) if value is not None else None


class ProfileResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    birth_date: BirthDate | None
    birth_time: MinuteTime | None
    timezone: str
    chronotype: Chronotype | None
    work_start: MinuteTime
    work_end: MinuteTime
    sleep_time: MinuteTime
    wake_time: MinuteTime = time(7)
    work_days: list[Weekday] = Field(default_factory=lambda: [1, 2, 3, 4, 5])
    lunch_start: MinuteTime = time(12)
    lunch_duration_min: LunchDuration = 60
    short_break_duration_min: BreakDuration = 15
    long_break_duration_min: BreakDuration = 30
    short_break_after_min: BreakAfter = 90
    long_break_after_min: BreakAfter = 120
    intensity_gap_min: IntensityGap = 10


class OnboardingProgress(BaseModel):
    completed_at: AwareDatetime | None
    next_step: Literal["birth_date", "chronotype", "first_tasks"] | None


class ProfileDocument(BaseModel):
    id: UUID
    email: str | None
    display_name: str | None
    profile: ProfileResponse | None
    onboarding: OnboardingProgress
