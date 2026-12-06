"""Explicit, version-checked recovery; run with python -m app.modules.schedule.repair."""

import argparse
import asyncio
from datetime import date
from uuid import UUID

from app.core.config import get_settings
from app.core.time import SystemClock
from app.db.session import create_engine, create_sessionmaker
from app.modules.schedule.models import ScheduleTrigger, SlotKind
from app.modules.schedule.reader import ScheduleReader
from app.modules.schedule.service import ScheduleService


async def repair(user_id: UUID, day: date, expected_version: int, *, apply: bool) -> None:
    engine = create_engine(get_settings())
    try:
        async with create_sessionmaker(engine)() as session, session.begin():
            service = ScheduleService(session, SystemClock())
            await service.lock_user(user_id)
            row = (await service.repository.active(user_id, (day,))).get(day)
            if row is None or row.version != expected_version:
                raise ValueError("Schedule version changed; inspect it again before recovery")
            orphaned = [s for s in row.slots if s.kind == SlotKind.TASK and s.task_id is None]
            print(f"Date: {day}; version: {row.version}; orphaned intervals: {len(orphaned)}")
            if not apply or not orphaned:
                return
            await service.replan(
                user_id,
                day,
                ScheduleTrigger.MANUAL_EDIT,
                expected_version=expected_version,
                recover_orphaned_history=True,
            )
            restored = await ScheduleReader(session).get(user_id, day)
            assert restored is not None
            print(f"Validated new version: {restored.version}; slots: {len(restored.slots)}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-id", type=UUID, required=True)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--expected-version", type=int, required=True)
    parser.add_argument(
        "--apply", action="store_true", help="Commit recovery (default: inspect only)"
    )
    args = parser.parse_args()
    asyncio.run(repair(args.user_id, args.date, args.expected_version, apply=args.apply))
