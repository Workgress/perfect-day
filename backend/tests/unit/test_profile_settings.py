from datetime import UTC, datetime, time
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import FrozenClock
from app.modules.users.models import User, UserProfile
from app.modules.users.repository import ProfileRepository
from app.modules.users.schemas import ProfileFields, ProfilePatch, ProfileResponse
from app.modules.users.service import ProfileService, ProfileValidationError

NOW = datetime(2026, 12, 2, tzinfo=UTC)
OWNER = UUID(int=1)


@pytest.fixture
def service() -> ProfileService:
    result = ProfileService(AsyncMock(spec=AsyncSession), FrozenClock(NOW))
    result.repository = MagicMock(spec=ProfileRepository)
    result.repository.get_user.return_value = User(id=OWNER, email="settings@example.com")
    result.repository.get.return_value = UserProfile(
        user_id=OWNER,
        **ProfileFields(
            display_name="Анна",
            timezone="Europe/Berlin",
            work_days=[1, 3],
            long_break_after_min=180,
        ).model_dump(),
        birth_at_utc=None,
        chronotype_source=None,
        onboarding_completed_at=None,
        updated_at=NOW,
    )
    return result


async def test_partial_update_uses_saved_regime_instead_of_patch_defaults(
    service: ProfileService,
) -> None:
    result = await service.update_profile(OWNER, ProfilePatch(short_break_after_min=150))
    assert result.profile.short_break_after_min == 150
    assert result.profile.long_break_after_min == 180
    assert result.profile.timezone == "Europe/Berlin"
    assert result.profile.work_days == [1, 3]
    assert result.document.display_name == "Анна"
    assert result.changed_fields == frozenset({"short_break_after_min"})
    assert result.document.profile is not None
    assert result.document.profile.short_break_after_min == 150


@pytest.mark.parametrize(
    "patch,field",
    [
        ({"long_break_after_min": 60}, "long_break_after_min"),
        ({"short_break_after_min": 180}, "long_break_after_min"),
        ({"short_break_duration_min": 60}, "long_break_duration_min"),
        ({"wake_time": "23:00:00"}, "wake_time"),
        ({"work_start": "19:00:00"}, "work_end"),
    ],
)
async def test_invalid_merged_regime_is_rejected_before_save(
    service: ProfileService,
    patch: dict[str, object],
    field: str,
) -> None:
    stored = service.repository.get.return_value
    before = {name: getattr(stored, name) for name in ProfileFields.model_fields}
    with pytest.raises(ProfileValidationError) as error:
        await service.update_profile(OWNER, ProfilePatch.model_validate(patch))
    assert error.value.body.details["fields"][0]["field"] == f"body.{field}"
    service.repository.save.assert_not_awaited()
    assert {name: getattr(stored, name) for name in ProfileFields.model_fields} == before


async def test_related_break_settings_can_be_changed_together(service: ProfileService) -> None:
    result = await service.update_profile(
        OWNER,
        ProfilePatch(
            short_break_duration_min=45,
            long_break_duration_min=60,
            short_break_after_min=240,
            long_break_after_min=300,
        ),
    )
    assert result.changed_fields == frozenset(
        {
            "short_break_duration_min",
            "long_break_duration_min",
            "short_break_after_min",
            "long_break_after_min",
        }
    )


async def test_display_name_trims_and_can_be_cleared(service: ProfileService) -> None:
    renamed = await service.update_profile(OWNER, ProfilePatch(display_name="  Мария  "))
    assert renamed.document.display_name == "Мария"
    cleared = await service.update_profile(OWNER, ProfilePatch(display_name=None))
    assert cleared.document.display_name is None
    assert cleared.changed_fields == frozenset({"display_name"})


async def test_reordered_work_days_do_not_trigger_profile_changed(service: ProfileService) -> None:
    changed = AsyncMock()
    scheduler = AsyncMock()
    document = await service.patch_document(
        OWNER, ProfilePatch(work_days=[3, 1]), changed, scheduler
    )
    assert document.profile is not None and document.profile.work_days == [1, 3]
    changed.assert_not_awaited()
    scheduler.assert_not_awaited()


async def test_new_settings_emit_changes_to_existing_transaction_hooks(
    service: ProfileService,
) -> None:
    changed = AsyncMock()
    scheduler = AsyncMock()
    await service.patch_document(OWNER, ProfilePatch(intensity_gap_min=0), changed, scheduler)
    changed.assert_awaited_once()
    scheduler.assert_awaited_once()
    assert scheduler.await_args.args[0].changed_fields == frozenset({"intensity_gap_min"})
    assert scheduler.await_args.args[0] == changed.await_args.args[0]


async def test_empty_work_week_and_disabled_lunch_are_preserved(service: ProfileService) -> None:
    result = await service.update_profile(OWNER, ProfilePatch(work_days=[], lunch_duration_min=0))
    assert result.document.profile is not None
    assert result.document.profile.work_days == []
    assert result.document.profile.lunch_duration_min == 0


@pytest.mark.parametrize(
    "field,value",
    [
        ("short_break_duration_min", 0),
        ("long_break_duration_min", 121),
        ("short_break_after_min", 4),
        ("long_break_after_min", 481),
        ("intensity_gap_min", -1),
        ("intensity_gap_min", 61),
        ("intensity_gap_min", True),
        ("lunch_duration_min", "60"),
        ("work_days", [1, 1]),
        ("work_days", [0]),
        ("work_days", [8]),
        ("work_days", [True]),
        ("work_days", ["1"]),
        ("wake_time", "07:00:01"),
        ("lunch_start", "12:00"),
        ("display_name", "   "),
        ("display_name", "a" * 101),
    ],
)
def test_invalid_public_settings_are_rejected(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        ProfilePatch.model_validate({field: value})


@pytest.mark.parametrize(
    "field",
    [
        "wake_time",
        "work_days",
        "lunch_start",
        "lunch_duration_min",
        "short_break_duration_min",
        "long_break_duration_min",
        "short_break_after_min",
        "long_break_after_min",
        "intensity_gap_min",
    ],
)
def test_regime_settings_cannot_be_cleared(field: str) -> None:
    with pytest.raises(ValidationError):
        ProfilePatch.model_validate({field: None})


def test_old_onboarding_receipts_can_still_be_read_with_default_settings() -> None:
    response = ProfileResponse.model_validate(
        {
            "birth_date": "2000-01-01",
            "birth_time": None,
            "timezone": "UTC",
            "chronotype": "dove",
            "work_start": "08:00:00",
            "work_end": "18:00:00",
            "sleep_time": "23:00:00",
        }
    )
    assert response.wake_time == time(7)
    assert response.short_break_duration_min == 15
    assert response.long_break_after_min == 120
