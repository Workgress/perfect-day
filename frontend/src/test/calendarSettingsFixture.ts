import type { SettingsDocument } from '@/shared/api/settings'
import { calendarFixture } from './calendarFixture'

export function calendarSettingsFixture(profile: SettingsDocument, from: string, to = from) {
  const count = (Date.parse(to) - Date.parse(from)) / 86_400_000 + 1
  const offset = profile.profile.timezone === 'Europe/Moscow' ? '+03:00' : '+05:00'
  const shift = (at: string) => {
    const original = new Date(at).getTime()
    const [hour, minute] = profile.profile.work_start.split(':').map(Number)
    return new Date(
      original + (hour * 60 + minute - 480) * 60_000 + (offset === '+03:00' ? 120 * 60_000 : 0),
    ).toISOString()
  }
  const fixtures = Array.from({ length: count }, (_, index) => {
    const date = new Date(Date.parse(from) + index * 86_400_000).toISOString().slice(0, 10)
    const fixture = calendarFixture(date)
    const prefix = date.replaceAll('-', '')
    const ids = new Map(fixture.tasks.map((task) => [task.id, prefix + task.id.slice(8)]))
    fixture.tasks = fixture.tasks.map((task) => ({ ...task, id: ids.get(task.id)! }))
    fixture.schedule.id = prefix + fixture.schedule.id.slice(8)
    fixture.schedule.slots = fixture.schedule.slots.map(
      (slot) =>
        ({
          ...slot,
          id: prefix + slot.id.slice(8),
          task_id: slot.task_id ? ids.get(slot.task_id)! : null,
        }) as typeof slot,
    )
    const row = fixture.response.days[0]
    const working = profile.profile.work_days.includes(
      new Date(`${date}T00:00:00Z`).getUTCDay() || 7,
    )
    fixture.schedule.timezone = profile.profile.timezone
    fixture.schedule.version = profile.profile.work_start === '08:00:00' ? 1 : 2
    row.schedule_ref.timezone = profile.profile.timezone
    row.schedule_ref.id = fixture.schedule.id
    row.schedule_ref.version = fixture.schedule.version
    fixture.schedule.slots = working
      ? fixture.schedule.slots.map((slot) => ({
          ...slot,
          start_at: shift(slot.start_at),
          end_at: shift(slot.end_at),
        }))
      : []
    row.free_windows = working
      ? row.free_windows.map((window) => ({
          start_at: shift(window.start_at),
          end_at: shift(window.end_at),
        }))
      : []
    if (!working)
      Object.assign(row.occupancy, { capacity_min: 0, busy_min: 0, free_min: 0, load_factor: null })
    return fixture
  })
  const sum = (field: 'capacity_min' | 'busy_min' | 'free_min') =>
    fixtures.reduce((total, fixture) => total + fixture.response.days[0].occupancy[field], 0)
  const capacity = sum('capacity_min'),
    busy = sum('busy_min')
  return {
    fixtures,
    response: {
      detail: 'full',
      from_date: from,
      to_date: to,
      timezone: profile.profile.timezone,
      days: fixtures.map((fixture) => fixture.response.days[0]),
      saved_days: fixtures.length,
      missing_days: 0,
      occupancy: {
        capacity_min: capacity,
        busy_min: busy,
        free_min: sum('free_min'),
        load_factor: capacity ? busy / capacity : null,
      },
    },
  }
}
