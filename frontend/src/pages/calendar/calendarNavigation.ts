import { isCalendarDate } from '@/shared/lib/dateTime'

export const CALENDAR_VIEWS = [
  { value: 'day', label: 'День' },
  { value: 'week', label: 'Неделя' },
  { value: 'month', label: 'Месяц' },
] as const

export type CalendarView = (typeof CALENDAR_VIEWS)[number]['value']

export const MIN_CALENDAR_DATE = '0001-01-01'
export const MAX_CALENDAR_DATE = '9999-12-31'

export function validCalendarDate(date: string | null): date is string {
  return Boolean(
    date && date >= MIN_CALENDAR_DATE && date <= MAX_CALENDAR_DATE && isCalendarDate(date),
  )
}

function instant(date: string) {
  return new Date(`${date}T00:00:00Z`)
}

function dateString(date: Date) {
  const year = date.getUTCFullYear()
  if (year < 1) return MIN_CALENDAR_DATE
  if (year > 9999) return MAX_CALENDAR_DATE
  return date.toISOString().slice(0, 10)
}

export function addCalendarDays(date: string, days: number) {
  const result = instant(date)
  result.setUTCDate(result.getUTCDate() + days)
  return dateString(result)
}

export function calendarRange(date: string, view: CalendarView) {
  if (view === 'day') return { start: date, end: date }
  if (view === 'week') {
    const weekday = (instant(date).getUTCDay() + 6) % 7
    return { start: addCalendarDays(date, -weekday), end: addCalendarDays(date, 6 - weekday) }
  }
  const start = `${date.slice(0, 7)}-01`
  const end = instant(start)
  end.setUTCMonth(end.getUTCMonth() + 1, 0)
  return { start, end: dateString(end) }
}

export function shiftCalendarDate(date: string, view: CalendarView, direction: -1 | 1) {
  if (view !== 'month') return addCalendarDays(date, direction * (view === 'week' ? 7 : 1))
  const target = instant(`${date.slice(0, 7)}-01`)
  target.setUTCMonth(target.getUTCMonth() + direction)
  if (target.getUTCFullYear() < 1) return MIN_CALENDAR_DATE
  if (target.getUTCFullYear() > 9999) return MAX_CALENDAR_DATE
  const last = instant(dateString(target))
  last.setUTCMonth(last.getUTCMonth() + 1, 0)
  target.setUTCDate(Math.min(Number(date.slice(8)), last.getUTCDate()))
  return dateString(target)
}

export function calendarDates(date: string, view: CalendarView) {
  const range = calendarRange(date, view)
  const start = view === 'month' ? calendarRange(range.start, 'week').start : range.start
  const end = view === 'month' ? calendarRange(range.end, 'week').end : range.end
  const dates: string[] = []
  for (let cursor = start; cursor <= end;) {
    dates.push(cursor)
    const next = addCalendarDays(cursor, 1)
    if (next === cursor) break
    cursor = next
  }
  return dates
}

export function calendarDateLabel(date: string, options: Intl.DateTimeFormatOptions) {
  return new Intl.DateTimeFormat('ru-RU', { ...options, timeZone: 'UTC' }).format(instant(date))
}

export function calendarPeriodLabel(date: string, view: CalendarView) {
  if (view === 'month') return calendarDateLabel(date, { month: 'long', year: 'numeric' })
  if (view === 'day')
    return calendarDateLabel(date, { day: 'numeric', month: 'long', year: 'numeric' })
  const range = calendarRange(date, view)
  return new Intl.DateTimeFormat('ru-RU', {
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  }).formatRange(instant(range.start), instant(range.end))
}
