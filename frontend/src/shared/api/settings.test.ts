import { settingsFixture } from '@/test/settingsFixture'
import { getSettings, saveSettings } from './settings'

describe('settings API', () => {
  it('reads the complete server profile', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => Response.json(settingsFixture())),
    )
    expect(await getSettings()).toEqual(settingsFixture())
  })
  it.each(['wake_time', 'work_days', 'short_break_duration_min', 'long_break_after_min'] as const)(
    'rejects a response missing %s instead of inventing defaults',
    async (key) => {
      const fixture = settingsFixture()
      delete (fixture.profile as Record<string, unknown>)[key]
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => Response.json(fixture)),
      )
      await expect(getSettings()).rejects.toThrow('Не удалось прочитать настройки')
    },
  )
  it('does not turn a missing save endpoint into local success', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => Response.json({ error: { code: 'NOT_FOUND' } }, { status: 404 })),
    )
    await expect(saveSettings({ short_break_duration_min: 30 })).rejects.toMatchObject({
      status: 404,
    })
    expect(Object.keys(localStorage).some((key) => key.startsWith('pd-local-profile:'))).toBe(false)
  })
})
