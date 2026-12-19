import { isCalendarDate } from '@/shared/lib/dateTime'
import type {
  CalendarDay,
  CalendarInterval,
  CalendarOccupancy,
  CalendarPeriod,
} from '@/shared/model/calendar'
import { http } from './http'
import { readExternalEvents, readSavedSchedule } from './planningValidation'
import { getTasks } from './tasks'
import type { Task } from '@/shared/model/task'

const record = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)
const minutes = (value: unknown): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
const timestamp = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value) &&
  Number.isFinite(Date.parse(value))

function invalid(): never {
  throw new Error('Сервер вернул некорректные данные календаря. Повторите загрузку.')
}

function occupancy(value: unknown): value is CalendarOccupancy {
  if (
    !record(value) ||
    !minutes(value.capacity_min) ||
    !minutes(value.busy_min) ||
    !minutes(value.free_min) ||
    value.busy_min + value.free_min !== value.capacity_min
  )
    return false
  return value.capacity_min === 0
    ? value.load_factor === null
    : typeof value.load_factor === 'number' &&
        Number.isFinite(value.load_factor) &&
        Math.abs(value.load_factor - value.busy_min / value.capacity_min) <= 0.000001
}

export function readCalendarDay(value: unknown, date: string): CalendarDay {
  if (
    !record(value) ||
    value.detail !== 'full' ||
    value.from_date !== date ||
    value.to_date !== date ||
    typeof value.timezone !== 'string' ||
    !Array.isArray(value.days) ||
    value.days.length !== 1
  )
    return invalid()
  try {
    new Intl.DateTimeFormat('ru-RU', { timeZone: value.timezone })
  } catch {
    return invalid()
  }
  const day: unknown = value.days[0]
  if (!record(day) || day.date !== date) return invalid()
  const external_events = readExternalEvents(day.external_events)
  if (day.status === 'missing') {
    if (
      day.schedule !== null ||
      day.schedule_ref !== null ||
      day.occupancy !== null ||
      day.free_windows !== null ||
      value.saved_days !== 0 ||
      value.missing_days !== 1 ||
      value.occupancy !== null
    )
      return invalid()
    return {
      date,
      timezone: value.timezone,
      status: 'missing',
      external_events,
      schedule: null,
      occupancy: null,
      free_windows: null,
    }
  }
  if (
    day.status !== 'saved' ||
    !record(day.schedule_ref) ||
    !occupancy(day.occupancy) ||
    !occupancy(value.occupancy) ||
    !Array.isArray(day.free_windows) ||
    value.saved_days !== 1 ||
    value.missing_days !== 0
  )
    return invalid()
  const schedule = readSavedSchedule(day.schedule)
  if (
    schedule.planned_date !== date ||
    schedule.id !== day.schedule_ref.id ||
    schedule.version !== day.schedule_ref.version ||
    schedule.timezone !== day.schedule_ref.timezone
  )
    return invalid()
  for (const field of ['capacity_min', 'busy_min', 'free_min'] as const)
    if (day.occupancy[field] !== value.occupancy[field]) return invalid()
  let end = -Infinity
  const windows: CalendarInterval[] = []
  for (const window of day.free_windows) {
    if (
      !record(window) ||
      !timestamp(window.start_at) ||
      !timestamp(window.end_at) ||
      Date.parse(window.start_at) <= end ||
      Date.parse(window.end_at) <= Date.parse(window.start_at)
    )
      return invalid()
    end = Date.parse(window.end_at)
    if (
      schedule.slots.some(
        (slot) =>
          Date.parse(slot.start_at) < end &&
          Date.parse(slot.end_at) > Date.parse(window.start_at as string),
      )
    )
      return invalid()
    windows.push({ start_at: window.start_at, end_at: window.end_at })
  }
  return {
    date,
    timezone: schedule.timezone,
    status: 'saved',
    external_events,
    schedule,
    occupancy: day.occupancy,
    free_windows: windows,
  }
}

export async function getCalendarDay(date: string, signal?: AbortSignal) {
  if (date < '0001-01-01' || !isCalendarDate(date)) throw new RangeError('Укажите дату YYYY-MM-DD.')
  return readCalendarDay(
    await http<unknown>('/schedule/period', {
      query: { from: date, to: date, detail: 'full' },
      signal,
      cache: 'no-store',
    }),
    date,
  )
}

function periodDates(from: string, to: string) {
  if (from < '0001-01-01' || to > '9999-12-31' || !isCalendarDate(from) || !isCalendarDate(to))
    throw new RangeError('Укажите даты YYYY-MM-DD.')
  const count = (Date.parse(to) - Date.parse(from)) / 86_400_000 + 1
  if (!Number.isInteger(count) || count < 1 || count > 42)
    throw new RangeError('Выберите период от 1 до 42 дней.')
  return Array.from({ length: count }, (_, index) =>
    new Date(Date.parse(from) + index * 86_400_000).toISOString().slice(0, 10),
  )
}

export function readCalendarPeriod(value: unknown, from: string, to: string): CalendarPeriod {
  const dates = periodDates(from, to)
  if (
    !record(value) ||
    value.detail !== 'full' ||
    value.from_date !== from ||
    value.to_date !== to ||
    typeof value.timezone !== 'string' ||
    !Array.isArray(value.days) ||
    value.days.length !== dates.length
  )
    return invalid()
  const rows = value.days
  const days = dates.map((date, index) => {
    const row: unknown = rows[index]
    if (!record(row)) return invalid()
    const saved = row.status === 'saved'
    return readCalendarDay(
      {
        ...value,
        from_date: date,
        to_date: date,
        days: [row],
        saved_days: saved ? 1 : 0,
        missing_days: saved ? 0 : 1,
        occupancy: row.occupancy,
      },
      date,
    )
  })
  const saved = days.filter((day) => day.status === 'saved').length
  if (value.saved_days !== saved || value.missing_days !== days.length - saved) return invalid()
  if (!saved) {
    if (value.occupancy !== null) return invalid()
  } else {
    if (!occupancy(value.occupancy)) return invalid()
    for (const field of ['capacity_min', 'busy_min', 'free_min'] as const)
      if (
        value.occupancy[field] !== days.reduce((sum, day) => sum + (day.occupancy?.[field] ?? 0), 0)
      )
        return invalid()
  }
  return {
    from_date: from,
    to_date: to,
    timezone: value.timezone,
    days,
    saved_days: saved,
    missing_days: days.length - saved,
    occupancy: value.occupancy as CalendarOccupancy | null,
  }
}

export async function getCalendarPeriod(from: string, to: string, signal?: AbortSignal) {
  periodDates(from, to)
  return readCalendarPeriod(
    await http<unknown>('/schedule/period', {
      query: { from, to, detail: 'full' },
      signal,
      cache: 'no-store',
    }),
    from,
    to,
  )
}

export async function getCalendarTasks(from: string, to: string, signal: AbortSignal) {
  periodDates(from, to)
  const tasks: Task[] = []
  const ids = new Set<string>()
  let total: number | undefined
  do {
    const page = await getTasks({ from, to, limit: 100, offset: tasks.length }, signal)
    if (
      (total !== undefined && total !== page.total) ||
      page.offset !== tasks.length ||
      tasks.length + page.items.length > page.total ||
      (!page.items.length && tasks.length < page.total)
    )
      throw new Error('Список задач изменился во время загрузки. Обновите календарь.')
    total = page.total
    for (const task of page.items) {
      if (ids.has(task.id) || task.planned_date < from || task.planned_date > to)
        throw new Error('Список задач изменился во время загрузки. Обновите календарь.')
      ids.add(task.id)
      tasks.push(task)
    }
  } while (tasks.length < total)
  return tasks
}
