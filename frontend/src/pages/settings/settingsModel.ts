import type { SettingsDocument } from '@/shared/api/settings'
import type { ProfilePatch } from '@/shared/model/profile'
import { isCalendarDate, localDate } from '@/shared/lib/dateTime'
import { isTime, minutes } from '@/pages/onboarding/model'

export type SettingsDraft = {
  display_name: string
  birth_date: string
  birth_time: string
  chronotype: string
  timezone: string
  sleep_time: string
  wake_time: string
  work_start: string
  work_end: string
  work_days: number[]
  lunch_start: string
  lunch_duration_min: string
  short_break_duration_min: string
  long_break_duration_min: string
  short_break_after_min: string
  long_break_after_min: string
  intensity_gap_min: string
}
export type SettingsErrors = Partial<Record<keyof SettingsDraft, string>>
export const TIME_FIELDS = [
  'birth_time',
  'sleep_time',
  'wake_time',
  'work_start',
  'work_end',
  'lunch_start',
] as const
export const NUMBER_FIELDS = [
  'lunch_duration_min',
  'short_break_duration_min',
  'long_break_duration_min',
  'short_break_after_min',
  'long_break_after_min',
  'intensity_gap_min',
] as const

export function settingsDraft(document: SettingsDocument): SettingsDraft {
  const p = document.profile
  return {
    display_name: document.display_name ?? '',
    birth_date: p.birth_date ?? '',
    birth_time: p.birth_time?.slice(0, 5) ?? '',
    chronotype: p.chronotype ?? '',
    timezone: p.timezone,
    sleep_time: p.sleep_time.slice(0, 5),
    wake_time: p.wake_time.slice(0, 5),
    work_start: p.work_start.slice(0, 5),
    work_end: p.work_end.slice(0, 5),
    work_days: [...p.work_days].sort(),
    lunch_start: p.lunch_start.slice(0, 5),
    lunch_duration_min: String(p.lunch_duration_min),
    short_break_duration_min: String(p.short_break_duration_min),
    long_break_duration_min: String(p.long_break_duration_min),
    short_break_after_min: String(p.short_break_after_min),
    long_break_after_min: String(p.long_break_after_min),
    intensity_gap_min: String(p.intensity_gap_min),
  }
}

export function settingsErrors(draft: SettingsDraft, now: Date): SettingsErrors {
  const errors: SettingsErrors = {}
  if (draft.display_name.trim().length > 100)
    errors.display_name = 'Имя должно быть не длиннее 100 символов.'
  let today: string
  try {
    today = localDate(now, draft.timezone)
  } catch {
    today = localDate(now, 'UTC')
    errors.timezone = 'Выберите существующий часовой пояс.'
  }
  if (!draft.timezone.trim()) errors.timezone = 'Выберите часовой пояс.'
  if (
    !isCalendarDate(draft.birth_date) ||
    draft.birth_date < '1900-01-01' ||
    draft.birth_date > today
  )
    errors.birth_date = 'Укажите дату рождения от 1900 года до сегодняшнего дня.'
  if (!['lark', 'dove', 'owl'].includes(draft.chronotype)) errors.chronotype = 'Выберите хронотип.'
  for (const key of TIME_FIELDS)
    if (!(key === 'birth_time' && draft[key] === '') && !isTime(draft[key]))
      errors[key] = 'Укажите время в формате ЧЧ:ММ.'
  if (!errors.work_start && !errors.work_end && draft.work_end <= draft.work_start)
    errors.work_end = 'Конец работы должен быть позже начала.'
  if (!errors.sleep_time && !errors.wake_time && draft.sleep_time === draft.wake_time)
    errors.wake_time = 'Время подъёма должно отличаться от времени отбоя.'
  const ranges = {
    lunch_duration_min: [0, 180],
    short_break_duration_min: [1, 120],
    long_break_duration_min: [1, 120],
    short_break_after_min: [5, 480],
    long_break_after_min: [5, 480],
    intensity_gap_min: [0, 60],
  }
  for (const key of NUMBER_FIELDS) {
    const [min, max] = ranges[key]
    if (!/^\d+$/.test(draft[key]) || Number(draft[key]) < min || Number(draft[key]) > max)
      errors[key] = `Укажите целое число от ${min} до ${max} минут.`
  }
  if (
    !errors.short_break_duration_min &&
    !errors.long_break_duration_min &&
    Number(draft.long_break_duration_min) < Number(draft.short_break_duration_min)
  )
    errors.long_break_duration_min = 'Длинный перерыв не должен быть короче короткого.'
  if (
    !errors.short_break_after_min &&
    !errors.long_break_after_min &&
    Number(draft.long_break_after_min) <= Number(draft.short_break_after_min)
  )
    errors.long_break_after_min = 'Порог длинного перерыва должен быть больше порога короткого.'
  return errors
}

export function settingsPatch(draft: SettingsDraft, saved: SettingsDraft): ProfilePatch {
  const patch: Record<string, unknown> = {}
  for (const key of Object.keys(draft) as (keyof SettingsDraft)[]) {
    if (JSON.stringify(draft[key]) === JSON.stringify(saved[key])) continue
    const value = draft[key]
    patch[key] =
      key === 'display_name'
        ? String(value).trim() || null
        : (TIME_FIELDS as readonly string[]).includes(key)
          ? value
            ? `${value}:00`
            : null
          : (NUMBER_FIELDS as readonly string[]).includes(key)
            ? Number(value)
            : value
  }
  return patch as ProfilePatch
}

export function daySegments(draft: SettingsDraft) {
  if (![draft.sleep_time, draft.wake_time, draft.work_start, draft.work_end].every(isTime))
    return []
  const sleep = minutes(draft.sleep_time),
    wake = minutes(draft.wake_time),
    start = minutes(draft.work_start),
    end = minutes(draft.work_end)
  if (sleep === wake || start >= end) return []
  const points = [...new Set([0, 1440, sleep, wake, start, end])].sort((a, b) => a - b)
  return points.slice(0, -1).map((from, index) => {
    const to = points[index + 1],
      mid = (from + to) / 2
    const asleep = sleep > wake ? mid < wake || mid >= sleep : mid >= sleep && mid < wake
    const kind = asleep
      ? 'sleep'
      : mid >= start && mid < end
        ? 'work'
        : mid < start
          ? 'morning'
          : 'evening'
    return {
      from,
      to,
      kind,
      label:
        kind === 'sleep'
          ? 'Сон'
          : kind === 'work'
            ? 'Рабочее окно'
            : kind === 'morning'
              ? 'Утро'
              : 'Вечер',
    }
  })
}
