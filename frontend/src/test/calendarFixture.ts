import { DAILY_SCHEDULE_FIXTURES } from '@/shared/fixtures/planning'
import type { SavedSchedule } from '@/shared/model/schedule'

export function calendarFixture(date = '2026-11-11') {
  const source = structuredClone(DAILY_SCHEDULE_FIXTURES.normal)
  const delta = Date.parse(date) - Date.parse(source.date)
  const shift = (at: string) => new Date(Date.parse(at) + delta).toISOString()
  const tasks = source.tasks.map((task) => ({ ...task, planned_date: date }))
  const schedule: SavedSchedule = {
    id: source.schedule!.id,
    planned_date: date,
    timezone: source.timezone,
    version: 1,
    algorithm_version: 'test-calendar',
    generated_at: shift('2026-11-11T02:00:00Z'),
    slots: source.slots.map((slot) => ({
      ...slot,
      start_at: shift(slot.start_at),
      end_at: shift(slot.end_at),
      reason_codes: [],
    })),
    unscheduled: [],
    metrics: {
      requested_min: 360,
      planned_min: 360,
      capacity_min: 480,
      high_intensity_min: 0,
      critical_level: 0,
      load_factor: 0.75,
      moved_min: 0,
    },
    warnings: [],
    moves: [],
  }
  const occupancy = { capacity_min: 480, busy_min: 360, free_min: 120, load_factor: 0.75 }
  const response = {
    detail: 'full',
    from_date: date,
    to_date: date,
    timezone: source.timezone,
    days: [
      {
        date,
        status: 'saved',
        schedule_ref: { id: schedule.id, version: 1, timezone: source.timezone },
        schedule,
        occupancy,
        free_windows: [
          ['09:30', '10:00'],
          ['14:30', '15:00'],
          ['17:00', '18:00'],
        ].map(([start, end]) => ({
          start_at: new Date(`${date}T${start}:00+05:00`).toISOString(),
          end_at: new Date(`${date}T${end}:00+05:00`).toISOString(),
        })),
      },
    ],
    saved_days: 1,
    missing_days: 0,
    occupancy,
  }
  return { date, tasks, schedule, response }
}

export function missingCalendarFixture(date = '2026-11-12') {
  return {
    detail: 'full',
    from_date: date,
    to_date: date,
    timezone: 'Asia/Yekaterinburg',
    days: [
      {
        date,
        status: 'missing',
        schedule_ref: null,
        schedule: null,
        occupancy: null,
        free_windows: null,
      },
    ],
    saved_days: 0,
    missing_days: 1,
    occupancy: null,
  }
}
