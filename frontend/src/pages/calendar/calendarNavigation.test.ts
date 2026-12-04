import {
  calendarDates,
  calendarRange,
  shiftCalendarDate,
  validCalendarDate,
} from './calendarNavigation'

describe('calendar navigation', () => {
  it.each([
    ['2026-01-31', 1, '2026-02-28'],
    ['2028-01-31', 1, '2028-02-29'],
    ['2026-03-31', -1, '2026-02-28'],
    ['2026-12-31', 1, '2027-01-31'],
    ['2026-01-01', -1, '2025-12-01'],
  ] as const)(
    'moves a month from %s without overflowing the destination month',
    (date, direction, expected) => {
      expect(shiftCalendarDate(date, 'month', direction)).toBe(expected)
    },
  )

  it('uses Monday through Sunday across a year boundary', () => {
    expect(calendarRange('2027-01-01', 'week')).toEqual({ start: '2026-12-28', end: '2027-01-03' })
    expect(calendarDates('2027-01-01', 'week')).toHaveLength(7)
    expect(shiftCalendarDate('2026-12-31', 'week', 1)).toBe('2027-01-07')
  })

  it('navigates calendar days across daylight saving dates', () => {
    expect(shiftCalendarDate('2026-03-29', 'day', 1)).toBe('2026-03-30')
    expect(shiftCalendarDate('2026-10-25', 'day', -1)).toBe('2026-10-24')
  })

  it('includes complete weeks in the month date selector', () => {
    const dates = calendarDates('2026-11-15', 'month')
    expect(dates).toHaveLength(42)
    expect(dates[0]).toBe('2026-10-26')
    expect(dates.at(-1)).toBe('2026-12-06')
    expect(calendarDates('2027-02-01', 'month')).toHaveLength(28)
  })

  it('keeps date navigation within the supported range', () => {
    expect(shiftCalendarDate('0001-01-01', 'day', -1)).toBe('0001-01-01')
    expect(shiftCalendarDate('9999-12-31', 'month', 1)).toBe('9999-12-31')
    expect(calendarDates('9999-12-31', 'month').at(-1)).toBe('9999-12-31')
  })

  it.each([null, '', '2026-02-29', '2026-13-01', '0000-01-01', '10000-01-01'])(
    'rejects invalid date %s',
    (date) => {
      expect(validCalendarDate(date)).toBe(false)
    },
  )
})
