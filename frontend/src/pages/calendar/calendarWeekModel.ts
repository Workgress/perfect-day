import { localDateTime } from '@/shared/lib/dateTime'
import type { CalendarDay, CalendarInterval } from '@/shared/model/calendar'
import type { ExternalEvent } from '@/shared/model/schedule'
import { calendarDateLabel, calendarPeriodLabel } from './calendarNavigation'
import type { SessionUser } from '@/stores/session'

export const WEEK_PIXELS_PER_MINUTE = 72 / 60
export function weekNonWorkingIntervals(
  date: string,
  user: SessionUser | null,
  range: { start: number; end: number },
) {
  const weekday = new Date(`${date}T00:00:00Z`).getUTCDay() || 7
  const workDays = user?.workDays ?? [1, 2, 3, 4, 5]
  const start = clockMinutes(user?.workStart ?? '08:00')
  const end = clockMinutes(user?.workEnd ?? '18:00')
  const sleep = clockMinutes(user?.sleepTime ?? '23:00')
  const wake = clockMinutes(user?.wakeTime ?? '07:00')
  const awake =
    sleep > wake
      ? [[wake, sleep]]
      : [
          [0, sleep],
          [wake, 1440],
        ]
  const work = workDays.includes(weekday)
    ? awake
        .map(([from, to]) => ({
          start: Math.max(start, from, range.start),
          end: Math.min(end, to, range.end),
        }))
        .filter((window) => window.start < window.end)
    : []
  const shaded: { start: number; end: number }[] = []
  let cursor = range.start
  for (const window of work) {
    if (cursor < window.start) shaded.push({ start: cursor, end: window.start })
    cursor = Math.max(cursor, window.end)
  }
  if (cursor < range.end) shaded.push({ start: cursor, end: range.end })
  return shaded.map((window) => ({
    top: (window.start - range.start) * WEEK_PIXELS_PER_MINUTE,
    height: (window.end - window.start) * WEEK_PIXELS_PER_MINUTE,
  }))
}
export function clockMinutes(clock: string) {
  const [hours, minutes] = clock.split(':').map(Number)
  return hours * 60 + minutes
}
export function weekMinute(at: string, date: string, timezone: string) {
  const local = localDateTime(new Date(at), timezone)
  const days = (Date.parse(local.slice(0, 10)) - Date.parse(date)) / 86_400_000
  return days * 1440 + clockMinutes(local.slice(11))
}
export function weekIntervalBounds(interval: CalendarInterval, date: string, timezone: string) {
  const start = weekMinute(interval.start_at, date, timezone)
  const end = weekMinute(interval.end_at, date, timezone)
  return {
    start,
    end:
      end > start
        ? end
        : start + (Date.parse(interval.end_at) - Date.parse(interval.start_at)) / 60_000,
  }
}
export function timedEvents(day: CalendarDay) {
  return (day.external_events ?? []).filter(
    (event): event is ExternalEvent & CalendarInterval =>
      event.start_at !== null && event.end_at !== null,
  )
}

export function weekTimeRange(
  days: (CalendarDay | undefined)[],
  workStart = '08:00',
  workEnd = '18:00',
) {
  const intervals = days.flatMap((day) => {
    if (!day) return []
    const saved = day.status === 'saved' ? [...day.schedule.slots, ...day.free_windows] : []
    return [...saved, ...timedEvents(day)].map((interval) =>
      weekIntervalBounds(interval, day.date, day.timezone),
    )
  })
  const start = Math.max(
    0,
    Math.floor(
      Math.min(480, clockMinutes(workStart), ...intervals.map((interval) => interval.start)) / 60,
    ) * 60,
  )
  const end = Math.min(
    1440,
    Math.ceil(
      Math.max(1140, clockMinutes(workEnd) + 60, ...intervals.map((interval) => interval.end)) / 60,
    ) * 60,
  )
  return {
    start,
    end,
    height: (end - start) * WEEK_PIXELS_PER_MINUTE,
    ticks: Array.from({ length: (end - start) / 60 + 1 }, (_, index) => start + index * 60),
  }
}
export function weekIntervalStyle(
  interval: CalendarInterval,
  date: string,
  timezone: string,
  start: number,
) {
  const bounds = weekIntervalBounds(interval, date, timezone)
  const visibleStart = Math.max(0, bounds.start)
  const duration = Math.min(1440, bounds.end) - visibleStart
  return {
    duration: (Date.parse(interval.end_at) - Date.parse(interval.start_at)) / 60_000,
    top: (visibleStart - start) * WEEK_PIXELS_PER_MINUTE + 2,
    height: Math.max(2, duration * WEEK_PIXELS_PER_MINUTE - 4),
  }
}
export function layoutWeekRows<T extends CalendarInterval>(
  rows: T[],
  day: CalendarDay,
  start: number,
) {
  const sorted = rows
    .map((row) => ({
      row,
      geometry: weekIntervalStyle(row, day.date, day.timezone, start),
      lane: 0,
      lanes: 1,
    }))
    .sort((a, b) => a.geometry.top - b.geometry.top)
  const ends: number[] = []
  let first = 0
  for (let i = 0; i < sorted.length; i++) {
    const item = sorted[i]
    if (ends.every((end) => end <= item.geometry.top)) {
      first = i
      ends.length = 0
    }
    const lane = ends.findIndex((end) => end <= item.geometry.top)
    item.lane = lane < 0 ? ends.length : lane
    ends[item.lane] = item.geometry.top + item.geometry.height
    if (lane < 0) for (let j = first; j < i; j++) sorted[j].lanes = ends.length
    item.lanes = ends.length
  }
  return sorted
}
export function decimalHours(minutes: number) {
  return `${new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 }).format(minutes / 60)} ч`
}
export function calendarWeekNumber(date: string) {
  const thursday = new Date(`${date}T00:00:00Z`)
  thursday.setUTCDate(thursday.getUTCDate() + 4 - (thursday.getUTCDay() || 7))
  const start = Date.parse(`${String(thursday.getUTCFullYear()).padStart(4, '0')}-01-01T00:00:00Z`)
  return Math.ceil(((thursday.getTime() - start) / 86_400_000 + 1) / 7)
}
export function calendarWeekTitle(dates: string[], selectedDate: string) {
  const from = dates[0],
    to = dates.at(-1)!
  if (from.slice(0, 7) === to.slice(0, 7))
    return `${Number(from.slice(8))}–${calendarDateLabel(to, { day: 'numeric', month: 'long' })}`
  if (from.slice(0, 4) === to.slice(0, 4))
    return `${calendarDateLabel(from, { day: 'numeric', month: 'long' })} – ${calendarDateLabel(to, { day: 'numeric', month: 'long' })}`
  return calendarPeriodLabel(selectedDate, 'week')
}
