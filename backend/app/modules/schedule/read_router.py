from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import AppError
from app.core.private_api import PrivateAPIRoute
from app.core.security import get_current_user
from app.core.time import LocalTimeError
from app.modules.schedule.calendar import calendar_period
from app.modules.schedule.calendar_schemas import CalendarPeriodQuery, CalendarPeriodResult
from app.modules.schedule.dependencies import get_schedule_reader
from app.modules.schedule.read_models import ScheduleReadResult
from app.modules.schedule.reader import ScheduleReader
from app.modules.tasks.schemas import TaskDate
from app.modules.users.models import User
from app.modules.users.repository import ProfileRepository
from app.modules.users.schemas import ProfileFields

router = APIRouter(prefix="/schedule", tags=["schedule"], route_class=PrivateAPIRoute)


class ScheduleReadQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: TaskDate = Field(description="Локальная дата расписания в формате YYYY-MM-DD")


def get_schedule_read_query(
    request: Request, query: Annotated[ScheduleReadQuery, Query()]
) -> ScheduleReadQuery:
    if len(request.query_params.getlist("date")) > 1:
        raise RequestValidationError(
            [{"loc": ("query", "date"), "type": "value_error", "msg": "Параметр повторяется"}]
        )
    return query


def get_calendar_period_query(
    request: Request, query: Annotated[CalendarPeriodQuery, Query()]
) -> CalendarPeriodQuery:
    for name in request.query_params:
        if len(request.query_params.getlist(name)) > 1:
            raise RequestValidationError(
                [{"loc": ("query", name), "type": "value_error", "msg": "Параметр повторяется"}]
            )
    return query


@router.get(
    "/period",
    response_model=CalendarPeriodResult,
    summary="Расписание, занятость и свободные окна за период",
    description=(
        "От 1 до 42 локальных дат from/to включительно. detail=summary возвращает сводки, "
        "detail=full добавляет сохранённые планы, свободные окна и внешние события. "
        "День без плана: status=missing и null вместо расчётов, без генерации расписания. "
        "Рабочий режим берётся из текущего профиля и применяется в часовом поясе каждой "
        "сохранённой версии. Сохранённые системные интервалы также исключаются из ёмкости. "
        "Итоги включают только сохранённые дни; missing_days показывает неполноту периода. "
        "Чтение не изменяет данные. Cache-Control: no-store."
    ),
)
async def read_calendar_period(
    user: Annotated[User, Depends(get_current_user)],
    reader: Annotated[ScheduleReader, Depends(get_schedule_reader)],
    query: Annotated[CalendarPeriodQuery, Depends(get_calendar_period_query)],
) -> CalendarPeriodResult:
    async with reader.session.begin():
        await reader.session.connection(
            execution_options={
                "isolation_level": "REPEATABLE READ",
                "postgresql_readonly": True,
            }
        )
        profile = await ProfileRepository(reader.session).get(user.id)
        if profile is None or profile.onboarding_completed_at is None:
            raise AppError(409, "ONBOARDING_REQUIRED", "Сначала завершите настройку профиля")
        try:
            settings = ProfileFields.model_validate(profile)
        except ValueError as exc:
            raise AppError(409, "PROFILE_INCOMPLETE", "Проверьте параметры режима") from exc
        days = await reader.get_period(user.id, query)
        try:
            events = await reader.get_period_events(user.id, days, settings.timezone)
            busy = await reader.get_period_busy(user.id, days, settings.timezone)
            return calendar_period(query, days, settings, events, busy)
        except (LocalTimeError, OverflowError) as exc:
            raise AppError(
                422, "VALIDATION_ERROR", "Дата недоступна в часовом поясе плана"
            ) from exc
        except ValueError as exc:
            raise AppError(
                409, "SCHEDULE_RESULT_INCOMPLETE", "Сохранённый результат расписания неполон"
            ) from exc


@router.get(
    "",
    response_model=ScheduleReadResult,
    summary="Прочитать сохранённое расписание на день",
    description=(
        "Возвращает активную сохранённую версию и внешние события в её дне, без пересчёта. "
        "Дата обязательна. День без задач возвращается как обычный план, включая системные "
        "интервалы. Ошибки: 404 SCHEDULE_NOT_FOUND, 409 ONBOARDING_REQUIRED, "
        "409 SCHEDULE_RESULT_INCOMPLETE, 422 VALIDATION_ERROR. "
        "Все ответы: Cache-Control: no-store."
    ),
)
async def read_schedule(
    user: Annotated[User, Depends(get_current_user)],
    reader: Annotated[ScheduleReader, Depends(get_schedule_reader)],
    query: Annotated[ScheduleReadQuery, Depends(get_schedule_read_query)],
) -> ScheduleReadResult:
    async with reader.session.begin():
        profile = await ProfileRepository(reader.session).get(user.id)
        if profile is None or profile.onboarding_completed_at is None:
            raise AppError(409, "ONBOARDING_REQUIRED", "Сначала завершите настройку профиля")
        result = await reader.get(user.id, query.date)
        if result is None:
            raise AppError(404, "SCHEDULE_NOT_FOUND", "Расписание не найдено")
        return result
