import type { ExternalEvent, SavedSchedule } from './schedule'

export type CalendarInterval = { start_at: string; end_at: string }

export type CalendarOccupancy = {
  capacity_min: number
  busy_min: number
  free_min: number
  load_factor: number | null
}

export type CalendarDay = {
  external_events?: ExternalEvent[]
  date: string
  timezone: string
} & (
  | { status: 'missing'; schedule: null; occupancy: null; free_windows: null }
  | {
      status: 'saved'
      schedule: SavedSchedule
      occupancy: CalendarOccupancy
      free_windows: CalendarInterval[]
    }
)

export type CalendarPeriod = {
  from_date: string
  to_date: string
  timezone: string
  days: CalendarDay[]
  saved_days: number
  missing_days: number
  occupancy: CalendarOccupancy | null
}
