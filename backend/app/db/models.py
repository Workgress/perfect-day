from app.db.base import Base
from app.modules.auth.models import AuthSession, EmailToken, ExternalIdentity, RefreshToken
from app.modules.imported_events.models import ImportedEvent
from app.modules.schedule.models import (
    OnboardingCompletion,
    Schedule,
    ScheduleSlot,
    TaskReplanReceipt,
)
from app.modules.tasks.models import Task
from app.modules.users.models import User, UserProfile

__all__ = [
    "AuthSession",
    "Base",
    "EmailToken",
    "ExternalIdentity",
    "ImportedEvent",
    "OnboardingCompletion",
    "RefreshToken",
    "Schedule",
    "ScheduleSlot",
    "Task",
    "TaskReplanReceipt",
    "User",
    "UserProfile",
    "metadata",
]

metadata = Base.metadata
