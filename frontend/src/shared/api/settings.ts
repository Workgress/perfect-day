import { isCalendarDate } from '@/shared/lib/dateTime'
import type { ProfileDocument, ProfilePatch } from '@/shared/model/profile'
import { http } from './http'

export type SettingsDocument = ProfileDocument & {
  profile: Required<NonNullable<ProfileDocument['profile']>>
}

function readSettings(value: SettingsDocument): SettingsDocument {
  const profile = value?.profile
  const time = (value: unknown) =>
    typeof value === 'string' && /^([01]\d|2[0-3]):[0-5]\d:00$/.test(value)
  const integer = (value: unknown, min: number, max: number) =>
    typeof value === 'number' && Number.isInteger(value) && value >= min && value <= max
  const invalid = () => {
    throw new Error('Не удалось прочитать настройки с сервера. Повторите загрузку.')
  }
  if (
    !value ||
    value.local ||
    typeof value.id !== 'string' ||
    (value.email !== null && typeof value.email !== 'string') ||
    !(value.display_name === null || typeof value.display_name === 'string') ||
    !profile ||
    typeof profile.timezone !== 'string' ||
    !['lark', 'dove', 'owl', null].includes(profile.chronotype) ||
    !(
      profile.birth_date === null ||
      (typeof profile.birth_date === 'string' && isCalendarDate(profile.birth_date))
    ) ||
    !(profile.birth_time === null || time(profile.birth_time)) ||
    !['work_start', 'work_end', 'sleep_time', 'wake_time', 'lunch_start'].every((key) =>
      time(profile[key as keyof typeof profile]),
    ) ||
    !Array.isArray(profile.work_days) ||
    !profile.work_days.every((day) => integer(day, 1, 7)) ||
    new Set(profile.work_days).size !== profile.work_days.length ||
    !integer(profile.lunch_duration_min, 0, 180) ||
    !integer(profile.short_break_duration_min, 1, 120) ||
    !integer(profile.long_break_duration_min, 1, 120) ||
    !integer(profile.short_break_after_min, 5, 480) ||
    !integer(profile.long_break_after_min, 5, 480) ||
    !integer(profile.intensity_gap_min, 0, 60) ||
    profile.work_end <= profile.work_start ||
    profile.sleep_time === profile.wake_time ||
    profile.long_break_duration_min < profile.short_break_duration_min ||
    profile.long_break_after_min <= profile.short_break_after_min ||
    !value.onboarding ||
    !['birth_date', 'chronotype', 'first_tasks', null].includes(value.onboarding.next_step)
  )
    return invalid()
  try {
    new Intl.DateTimeFormat('ru', { timeZone: profile.timezone })
  } catch {
    return invalid()
  }
  return value
}

export async function getSettings(signal?: AbortSignal) {
  return readSettings(await http<SettingsDocument>('/me', { signal, cache: 'no-store' }))
}

export async function saveSettings(body: ProfilePatch, signal?: AbortSignal) {
  return readSettings(
    await http<SettingsDocument>('/me/profile', { method: 'PATCH', body, signal }),
  )
}
