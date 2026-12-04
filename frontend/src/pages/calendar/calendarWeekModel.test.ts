import { calendarFixture } from '@/test/calendarFixture'
import { readCalendarDay } from '@/shared/api/calendar'
import {
  calendarWeekNumber,
  calendarWeekTitle,
  weekIntervalStyle,
  weekMinute,
  weekTimeRange,
} from './calendarWeekModel'
import { calendarDates } from './calendarNavigation'

describe('week calendar geometry', () => {
  it('uses 72 pixels per hour and a two-pixel inset on both sides of each event', () => {
    const interval = { start_at: '2026-10-14T09:00:00+05:00', end_at: '2026-10-14T10:30:00+05:00' }
    expect(weekIntervalStyle(interval, '2026-10-14', 'Asia/Yekaterinburg', 480)).toEqual({
      duration: 90,
      top: 74,
      height: 104,
    })
  })
  it('keeps adjacent five-minute events separate', () => {
    const one = weekIntervalStyle(
      { start_at: '2026-10-14T08:00:00Z', end_at: '2026-10-14T08:05:00Z' },
      '2026-10-14',
      'UTC',
      480,
    )
    const two = weekIntervalStyle(
      { start_at: '2026-10-14T08:05:00Z', end_at: '2026-10-14T08:10:00Z' },
      '2026-10-14',
      'UTC',
      480,
    )
    expect(one.height).toBe(2)
    expect(one.top + one.height).toBeLessThan(two.top)
  })
  it('uses the saved schedule timezone and recognizes midnight at the end of the day', () => {
    expect(weekMinute('2026-11-10T19:00:00Z', '2026-11-11', 'Asia/Yekaterinburg')).toBe(0)
    expect(weekMinute('2026-11-11T19:00:00Z', '2026-11-11', 'Asia/Yekaterinburg')).toBe(1440)
  })
  it('preserves a positive interval across the repeated DST hour', () => {
    const geometry = weekIntervalStyle(
      { start_at: '2026-10-25T02:30:00+02:00', end_at: '2026-10-25T02:15:00+01:00' },
      '2026-10-25',
      'Europe/Berlin',
      0,
    )
    expect(geometry.duration).toBe(45)
    expect(geometry.height).toBe(50)
  })
  it('expands the scale for events outside the usual 08:00–19:00 view', () => {
    const fixture = calendarFixture()
    const day = readCalendarDay(fixture.response, fixture.date)
    expect(weekTimeRange([day])).toMatchObject({ start: 480, end: 1140, height: 792 })
    if (day.status !== 'saved') throw new Error('Expected saved day')
    day.schedule.slots[0] = {
      ...day.schedule.slots[0],
      start_at: '2026-11-11T20:15:00+05:00',
      end_at: '2026-11-11T21:45:00+05:00',
    }
    expect(weekTimeRange([day]).end).toBe(1320)
  })
  it.each([
    ['2026-10-14', 42],
    ['2021-01-01', 53],
    ['2021-01-04', 1],
  ])('computes ISO week numbers for %s', (date, week) => {
    expect(calendarWeekNumber(date)).toBe(week)
  })
  it('keeps month and year boundaries in the range heading', () => {
    expect(calendarWeekTitle(calendarDates('2026-10-14', 'week'), '2026-10-14')).toBe(
      '12–18 октября',
    )
    expect(calendarWeekTitle(calendarDates('2026-11-01', 'week'), '2026-11-01')).toBe(
      '26 октября – 1 ноября',
    )
    const title = calendarWeekTitle(calendarDates('2027-01-01', 'week'), '2027-01-01')
    expect(title).toContain('2026')
    expect(title).toContain('2027')
  })
})
