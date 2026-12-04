import { calendarFixture, missingCalendarFixture } from './calendarFixture'
import type { Task } from '@/shared/model/task'

export function calendarWeekDayFixture(date: string) {
  const fixture = calendarFixture(date)
  const prefix = date.replaceAll('-', '')
  const ids = new Map(fixture.tasks.map((task) => [task.id, prefix + task.id.slice(8)]))
  fixture.tasks = fixture.tasks.map((task) => ({
    ...task,
    id: ids.get(task.id)!,
    title: `${task.title} · ${date}`,
  }))
  fixture.schedule.slots = fixture.schedule.slots.map(
    (slot) =>
      ({
        ...slot,
        id: prefix + slot.id.slice(8),
        task_id: slot.task_id ? ids.get(slot.task_id)! : null,
      }) as typeof slot,
  )
  fixture.schedule.id = prefix + fixture.schedule.id.slice(8)
  fixture.response.days[0].schedule_ref.id = fixture.schedule.id
  const weekday = new Date(`${date}T00:00:00Z`).getUTCDay()
  if ([0, 2, 6].includes(weekday))
    return { date, tasks: [] as Task[], response: missingCalendarFixture(date) }
  if (weekday === 4) {
    fixture.tasks = []
    fixture.schedule.slots = []
    fixture.response.days[0].free_windows = [
      { start_at: `${date}T03:00:00Z`, end_at: `${date}T07:00:00Z` },
      { start_at: `${date}T08:00:00Z`, end_at: `${date}T13:00:00Z` },
    ]
    Object.assign(fixture.response.occupancy, {
      capacity_min: 540,
      busy_min: 0,
      free_min: 540,
      load_factor: 0,
    })
  }
  return { date, tasks: fixture.tasks, response: fixture.response }
}

export function calendarWeekFixture(from = '2026-11-09', to = '2026-11-15') {
  const count = (Date.parse(to) - Date.parse(from)) / 86_400_000 + 1
  const fixtures = Array.from({ length: count }, (_, index) =>
    calendarWeekDayFixture(
      new Date(Date.parse(from) + index * 86_400_000).toISOString().slice(0, 10),
    ),
  )
  const days = fixtures.map((fixture) => fixture.response.days[0])
  const saved = days.filter((day) => day.status === 'saved')
  const total = (field: 'capacity_min' | 'busy_min' | 'free_min') =>
    saved.reduce((sum, day) => sum + (day.occupancy?.[field] ?? 0), 0)
  const occupancy = saved.length
    ? {
        capacity_min: total('capacity_min'),
        busy_min: total('busy_min'),
        free_min: total('free_min'),
        load_factor: total('capacity_min') ? total('busy_min') / total('capacity_min') : null,
      }
    : null
  return {
    fixtures,
    response: {
      detail: 'full',
      from_date: from,
      to_date: to,
      timezone: 'Asia/Yekaterinburg',
      days,
      saved_days: saved.length,
      missing_days: days.length - saved.length,
      occupancy,
    },
  }
}
