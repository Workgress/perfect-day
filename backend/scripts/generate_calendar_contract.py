import argparse
from pathlib import Path

from pydantic import TypeAdapter

from app.modules.schedule.calendar_schemas import CalendarPeriodQuery, CalendarPeriodResult
from scripts.generate_biorhythm_vectors import render

CONTRACT_PATH = (
    Path(__file__).resolve().parents[2] / "contracts/fixtures/calendar_period.contract.json"
)


def content() -> bytes:
    return render(
        {
            "method": "GET",
            "path": "/api/v1/schedule/period",
            "implementation_stage": 3,
            "authentication": "current_user",
            "cache_control": "no-store",
            "semantics": {
                "date_selection": (
                    "saved planned_date, inclusive from/to, ascending, maximum 42 days"
                ),
                "timezone": "current profile timezone; saved versions retain their own timezone",
                "missing_day": (
                    "status=missing (HTTP 200), no generation, null occupancy, schedule and "
                    "free windows; full detail may include external events"
                ),
                "empty_plan": "status=saved, normal system intervals and calculated occupancy",
                "read_only": "never generate, replan, or change saved versions",
                "consistency": (
                    "profile, plans and external events share a repeatable-read "
                    "read-only transaction"
                ),
                "summary": "day references and occupancy, without slots or free windows",
                "full": "summary plus day read model, free windows and optional external events",
                "intervals": "UTC half-open intervals; actual elapsed time including DST",
                "occupancy": (
                    "union of task and busy external event intervals clipped to available "
                    "working intervals"
                ),
                "availability_basis": (
                    "current profile work days, work/wake/sleep times and lunch in saved timezone; "
                    "saved lunch/break/rest slots also block availability"
                ),
                "dst_boundaries": (
                    "fold: earliest start, latest end; gap: shift forward by transition offset"
                ),
                "minute_rounding": (
                    "floor daily capacity and free elapsed minutes after summing intervals; "
                    "busy=capacity-free; exact timestamps retained in free_windows"
                ),
                "free_windows": (
                    "available intervals minus the union of tasks and busy external events, "
                    "sorted and merged"
                ),
                "period_totals": (
                    "sum saved days only; missing_days explicitly marks incomplete data"
                ),
                "incomplete_saved_plan": "fail the request, never treat a corrupt plan as missing",
                "query_parameters": (
                    "required from/to; optional detail=summary|full; reject repeats"
                ),
            },
            "errors": {
                "401": ["AUTHENTICATION_REQUIRED"],
                "409": ["ONBOARDING_REQUIRED", "PROFILE_INCOMPLETE", "SCHEDULE_RESULT_INCOMPLETE"],
                "422": ["VALIDATION_ERROR"],
            },
            "query_schema": CalendarPeriodQuery.model_json_schema(mode="validation"),
            "response_schema": TypeAdapter(CalendarPeriodResult).json_schema(mode="serialization"),
        }
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    contract = content()
    if args.check:
        if not CONTRACT_PATH.exists() or CONTRACT_PATH.read_bytes() != contract:
            print("Outdated calendar_period.contract.json; regenerate without --check")
            return 1
        print("Calendar period contract is current")
    else:
        CONTRACT_PATH.write_bytes(contract)
        print(f"Wrote {CONTRACT_PATH.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
