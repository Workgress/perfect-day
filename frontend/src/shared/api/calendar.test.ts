import { calendarFixture, missingCalendarFixture } from '@/test/calendarFixture'
import { getCalendarDay, readCalendarDay, readCalendarPeriod, getCalendarPeriod } from './calendar'
import { calendarWeekFixture } from '@/test/calendarWeekFixture'

describe('calendar day API', () => {
  it('reads the saved version and server-calculated free windows', () => {
    const { date, response } = calendarFixture()
    const result = readCalendarDay(response, date)
    expect(result.status).toBe('saved')
    expect(result.occupancy?.free_min).toBe(120)
    expect(result.free_windows).toHaveLength(3)
    expect(result.schedule?.slots.some((slot) => slot.kind === 'lunch')).toBe(true)
  })
  it('keeps missing occupancy unknown', () => {
    expect(readCalendarDay(missingCalendarFixture(), '2026-11-12')).toMatchObject({
      status: 'missing',
      occupancy: null,
      free_windows: null,
    })
  })
  it.each(['date', 'reference', 'occupancy', 'overlap', 'order', 'timezone'] as const)(
    'rejects inconsistent %s data',
    (caseName) => {
      const { date, response } = calendarFixture()
      if (caseName === 'date') response.from_date = '2026-11-12'
      if (caseName === 'reference') response.days[0].schedule_ref.version = 2
      if (caseName === 'occupancy') response.days[0].occupancy.busy_min = 500
      if (caseName === 'overlap') response.days[0].free_windows[0].end_at = '2026-11-11T06:00:00Z'
      if (caseName === 'order') response.days[0].free_windows.reverse()
      if (caseName === 'timezone') response.timezone = 'invalid/zone'
      expect(() => readCalendarDay(response, date)).toThrow()
    },
  )
  it('requests one full day without any write request', async () => {
    const { date, response } = calendarFixture()
    const request = vi.fn(async () => Response.json(response))
    vi.stubGlobal('fetch', request)
    await getCalendarDay(date)
    const [url, init] = request.mock.calls[0] as unknown as [URL, RequestInit]
    const parsed = new URL(String(url))
    expect(parsed.pathname).toMatch(/\/schedule\/period$/)
    expect(Object.fromEntries(parsed.searchParams)).toEqual({
      from: date,
      to: date,
      detail: 'full',
    })
    expect(init.method ?? 'GET').toBe('GET')
    expect(init.cache).toBe('no-store')
  })
})

describe('calendar period API', () => {
  it('reads seven ordered days and totals only saved schedules', () => {
    const { response } = calendarWeekFixture()
    const result = readCalendarPeriod(response, '2026-11-09', '2026-11-15')
    expect(result.days).toHaveLength(7)
    expect(result.saved_days).toBe(4)
    expect(result.missing_days).toBe(3)
    expect(result.occupancy?.busy_min).toBe(1080)
    expect(result.days[1].occupancy).toBeNull()
  })
  it.each(['missing-day', 'order', 'totals', 'counts'] as const)(
    'rejects inconsistent %s data',
    (caseName) => {
      const { response } = calendarWeekFixture()
      if (caseName === 'missing-day') response.days.pop()
      if (caseName === 'order') response.days.reverse()
      if (caseName === 'totals') response.occupancy!.busy_min += 1
      if (caseName === 'counts') response.saved_days = 7
      expect(() => readCalendarPeriod(response, '2026-11-09', '2026-11-15')).toThrow()
    },
  )
  it('requests the entire week in one read-only request', async () => {
    const request = vi.fn(async () => Response.json(calendarWeekFixture().response))
    vi.stubGlobal('fetch', request)
    await getCalendarPeriod('2026-11-09', '2026-11-15')
    const [url, init] = request.mock.calls[0] as unknown as [URL, RequestInit]
    expect(Object.fromEntries(new URL(String(url)).searchParams)).toEqual({
      from: '2026-11-09',
      to: '2026-11-15',
      detail: 'full',
    })
    expect(init.method ?? 'GET').toBe('GET')
  })
})
