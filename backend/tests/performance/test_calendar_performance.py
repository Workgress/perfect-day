import json
import sys
from datetime import timedelta
from time import perf_counter_ns
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import FrozenClock
from app.modules.planner.contracts import PlanContext
from app.modules.planner.engine import build_schedule
from app.modules.schedule.adapters import profile_snapshot, task_snapshot
from app.modules.schedule.models import ScheduleTrigger
from app.modules.schedule.service import ScheduleService
from app.modules.tasks.models import TaskStatus, TaskType
from app.modules.users.models import User, UserProfile
from app.modules.users.service import ProfileService
from scripts.benchmark_planner import timing_summary
from tests.db.factories import make_task
from tests.integration.test_schedule_read_api import DAY, snapshot
from tests.integration.test_schedule_read_api import alembic_config as alembic_config
from tests.integration.test_schedule_read_api import auth_api as auth_api
from tests.integration.test_schedule_read_api import engine as engine
from tests.integration.test_schedule_read_api import migrated_url as migrated_url
from tests.integration.test_schedule_read_api import schedule_api as schedule_api
from tests.integration.test_schedule_read_api import tasks_api as tasks_api
from tests.integration.test_tasks_api import NOW, TasksAPI

pytestmark = [pytest.mark.docker, pytest.mark.performance]
DAYS = 42
TASKS_PER_DAY = 12
SAMPLES = 10
WARMUPS = 2
P95_BUDGET_MS = 1000


@pytest.mark.parametrize("detail", ["summary", "full"])
async def test_populated_month_has_bounded_queries_and_latency(
    schedule_api: TasksAPI,
    pytestconfig: pytest.Config,
    detail: str,
) -> None:
    if (
        pytestconfig.getoption("cov_source", default=[])
        or sys.gettrace() is not None
        or sys.getprofile() is not None
    ):
        pytest.skip("Measure separately without coverage, profiling or a debugger")
    api = schedule_api
    clock = FrozenClock(NOW)
    async with AsyncSession(api.auth.engine) as session, session.begin():
        user = await session.get(User, api.user_id)
        profile = await session.get(UserProfile, api.user_id)
        assert user is not None and profile is not None
        profile.work_days = list(range(1, 8))
        await session.flush()
        settings = profile_snapshot(await ProfileService(session, clock).get_profile(api.user_id))
        scheduler = ScheduleService(session, clock)
        for offset in range(DAYS):
            day = DAY + timedelta(days=offset)
            tasks = [
                await make_task(
                    session, user, type=TaskType.ROUTINE, duration_min=15, planned_date=day
                )
                for _ in range(TASKS_PER_DAY)
            ]
            plan = build_schedule(
                PlanContext(
                    settings,
                    day,
                    NOW,
                    tuple(task_snapshot(task) for task in tasks),
                    "initial",
                )
            )
            assert not plan.unscheduled
            for task in tasks:
                task.status = TaskStatus.SCHEDULED
            await scheduler._save_plan(api.user_id, plan, ScheduleTrigger.INITIAL)
    before = await snapshot(api)
    statements: list[str] = []

    def capture(conn: Any, cursor: Any, sql: str, *args: Any) -> None:
        statements.append(sql)

    durations = []
    query_counts = []
    event.listen(api.auth.engine.sync_engine, "before_cursor_execute", capture)
    try:
        for index in range(WARMUPS + SAMPLES):
            statements.clear()
            start = perf_counter_ns()
            response = await api.auth.client.get(
                "/api/v1/schedule/period",
                params={
                    "from": DAY.isoformat(),
                    "to": (DAY + timedelta(days=DAYS - 1)).isoformat(),
                    "detail": detail,
                },
                headers={"Authorization": f"Bearer {api.token}"},
            )
            elapsed = (perf_counter_ns() - start) / 1_000_000
            assert response.status_code == 200, response.text
            payload = response.json()
            assert payload["saved_days"] == DAYS and payload["missing_days"] == 0
            assert all(
                day["occupancy"]["busy_min"] == TASKS_PER_DAY * 15 for day in payload["days"]
            )
            assert all(sql.lstrip().upper().startswith("SELECT") for sql in statements)
            if index >= WARMUPS:
                durations.append(elapsed)
                query_counts.append(len(statements))
        for length in (1, 7):
            statements.clear()
            response = await api.auth.client.get(
                "/api/v1/schedule/period",
                params={
                    "from": DAY.isoformat(),
                    "to": (DAY + timedelta(days=length - 1)).isoformat(),
                    "detail": detail,
                },
                headers={"Authorization": f"Bearer {api.token}"},
            )
            assert response.status_code == 200, response.text
            query_counts.append(len(statements))
    finally:
        event.remove(api.auth.engine.sync_engine, "before_cursor_execute", capture)
    assert len(set(query_counts)) == 1 and query_counts[0] <= 8
    assert await snapshot(api) == before
    metrics = timing_summary(durations)
    print(
        json.dumps(
            {
                "scenario": "populated_calendar_month",
                "detail": detail,
                "transport": "in-process ASGI; Docker PostgreSQL and Redis; no proxy or TLS",
                "days": DAYS,
                "tasks": DAYS * TASKS_PER_DAY,
                "queries": query_counts[0],
                "samples": SAMPLES,
                "warmups": WARMUPS,
                "p95_budget_ms": P95_BUDGET_MS,
                **metrics,
            }
        )
    )
    assert metrics["p95_ms"] < P95_BUDGET_MS
