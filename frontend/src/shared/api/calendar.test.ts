import { calendarFixture, missingCalendarFixture } from '@/test/calendarFixture'
import { getCalendarDay, readCalendarDay } from './calendar'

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
