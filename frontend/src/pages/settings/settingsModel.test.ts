import { settingsFixture } from '@/test/settingsFixture'
import { settingsDraft, settingsErrors, settingsPatch, daySegments } from './settingsModel'

const now = new Date('2026-12-04T10:00:00Z')
describe('settings validation', () => {
  it('accepts a night sleep window and disabled work days and lunch', () => {
    const draft = { ...settingsDraft(settingsFixture()), work_days: [], lunch_duration_min: '0' }
    expect(settingsErrors(draft, now)).toEqual({})
    expect(settingsPatch(draft, settingsDraft(settingsFixture()))).toEqual({
      work_days: [],
      lunch_duration_min: 0,
    })
  })
  it.each([
    ['work_end', '07:00'],
    ['wake_time', '23:00'],
    ['short_break_duration_min', '0'],
    ['long_break_duration_min', '121'],
    ['long_break_after_min', '90'],
    ['intensity_gap_min', '61'],
    ['lunch_duration_min', '1.5'],
    ['birth_date', '2027-01-01'],
    ['birth_date', '2003-02-29'],
    ['timezone', 'Unknown/Zone'],
  ] as const)('rejects invalid %s: %s', (key, value) => {
    expect(
      settingsErrors({ ...settingsDraft(settingsFixture()), [key]: value }, now)[key],
    ).toBeTruthy()
  })
  it('validates related break settings together', () => {
    const draft = { ...settingsDraft(settingsFixture()), short_break_duration_min: '45' }
    expect(settingsErrors(draft, now).long_break_duration_min).toBeTruthy()
    expect(settingsErrors({ ...draft, long_break_duration_min: '60' }, now)).toEqual({})
  })
  it('sends changed fields only with API time precision and numeric values', () => {
    const saved = settingsDraft(settingsFixture())
    expect(
      settingsPatch(
        {
          ...saved,
          display_name: '  Анна Петрова  ',
          birth_time: '12:37',
          lunch_duration_min: '0',
          wake_time: '06:45',
        },
        saved,
      ),
    ).toEqual({
      display_name: 'Анна Петрова',
      birth_time: '12:37:00',
      lunch_duration_min: 0,
      wake_time: '06:45:00',
    })
    expect(
      settingsPatch(
        { ...saved, display_name: '', birth_time: '' },
        { ...saved, birth_time: '12:00' },
      ),
    ).toEqual({ display_name: null, birth_time: null })
  })
  it('builds the day preview from actual sleep and work settings', () => {
    const segments = daySegments(settingsDraft(settingsFixture()))
    expect(segments.filter((s) => s.kind === 'sleep').reduce((n, s) => n + s.to - s.from, 0)).toBe(
      480,
    )
    expect(segments.find((s) => s.kind === 'work')).toMatchObject({ from: 480, to: 1080 })
    expect(segments.reduce((n, s) => n + s.to - s.from, 0)).toBe(1440)
  })
})
