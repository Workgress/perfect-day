import { useSessionStore, type SessionUser } from '@/stores/session'

export function calendarProfileKey(user: SessionUser | null, timezone: string) {
  return JSON.stringify([
    timezone,
    user?.birthDate,
    user?.birthTime,
    user?.chronotype,
    user?.workStart,
    user?.workEnd,
    user?.sleepTime,
    user?.wakeTime,
    user?.workDays,
    user?.lunchStart,
    user?.lunchDurationMin,
    user?.shortBreakDurationMin,
    user?.longBreakDurationMin,
    user?.shortBreakAfterMin,
    user?.longBreakAfterMin,
    user?.intensityGapMin,
  ])
}

export function useCalendarProfile() {
  const user = useSessionStore((state) => state.user)
  const timezone = useSessionStore((state) => state.timezone)
  return calendarProfileKey(user, timezone)
}
