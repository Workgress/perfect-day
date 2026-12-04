import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryRouter, Link, Outlet, RouterProvider } from 'react-router'
import { useSessionStore } from '@/stores/session'
import { settingsFixture } from '@/test/settingsFixture'
import { calendarSettingsFixture } from '@/test/calendarSettingsFixture'
import { createBiorhythmDemoPoints, BIORHYTHM_SNAPSHOT_FIXTURE } from '@/shared/fixtures/biorhythms'
import { SettingsPage } from '@/pages/settings/SettingsPage'
import { CalendarPage } from './CalendarPage'

const date = '2026-11-11'
function setup(defer = false, combined = false) {
  let document = settingsFixture()
  const state = {
    defer,
    release: () => {},
    signals: [] as AbortSignal[],
    failRefresh: false,
    writes: [] as Record<string, unknown>[],
  }
  const requests = vi.fn<typeof fetch>(async (input, init) => {
    const url = new URL(String(input))
    const from = url.searchParams.get('from') ?? date,
      to = url.searchParams.get('to') ?? from
    if (url.pathname.endsWith('/me/profile')) {
      const patch = JSON.parse(String(init?.body))
      state.writes.push(patch)
      const { display_name, ...profile } = patch
      document = {
        ...document,
        display_name: display_name ?? document.display_name,
        profile: { ...document.profile, ...profile },
      }
      return Response.json(document)
    }
    if (url.pathname.endsWith('/me')) return Response.json(document)
    if (url.pathname.endsWith('/schedule/period')) {
      const response = calendarSettingsFixture(document, from, to).response
      if (init?.signal) state.signals.push(init.signal)
      if (state.defer) {
        state.defer = false
        await new Promise<void>((resolve) => {
          state.release = resolve
        })
      }
      if (state.failRefresh)
        return Response.json(
          { error: { code: 'INTERNAL_ERROR', message: 'Сервис временно недоступен' } },
          { status: 500 },
        )
      return Response.json(response)
    }
    if (url.pathname.endsWith('/tasks')) {
      const selected = url.searchParams.get('date')
      const tasks = calendarSettingsFixture(
        document,
        selected ?? from,
        selected ?? to,
      ).fixtures.flatMap((fixture) => fixture.tasks)
      const offset = Number(url.searchParams.get('offset') ?? 0)
      return Response.json({
        items: tasks.slice(offset, offset + 100),
        total: tasks.length,
        offset,
        limit: 100,
      })
    }
    if (url.pathname.endsWith('/biorhythms/now'))
      return Response.json({ ...BIORHYTHM_SNAPSHOT_FIXTURE, timezone: document.profile.timezone })
    if (url.pathname.endsWith('/biorhythms'))
      return Response.json({
        timezone: document.profile.timezone,
        algorithm_version: 'test',
        start: from,
        end: to,
        step: 'day',
        period: null,
        points: createBiorhythmDemoPoints(from, to),
      })
    if (url.pathname.endsWith('/critical-days'))
      return Response.json({
        timezone: document.profile.timezone,
        algorithm_version: 'test',
        start: from,
        end: to,
        days: [],
      })
    throw new Error(`Unexpected request ${url.pathname}`)
  })
  vi.stubGlobal('fetch', requests)
  useSessionStore.getState().signIn({ accessToken: 'settings-calendar-test' })
  useSessionStore.getState().applyProfile(document)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = createMemoryRouter(
    [
      {
        element: (
          <>
            <nav>
              <Link to={`/calendar?date=${date}&view=day&source=settings#calendar`}>
                К календарю
              </Link>
              <Link to="/settings">К настройкам</Link>
            </nav>
            <Outlet />
          </>
        ),
        children: [
          { path: '/calendar', element: <CalendarPage /> },
          { path: '/settings', element: <SettingsPage /> },
          {
            path: '/combined',
            element: (
              <>
                <CalendarPage />
                <SettingsPage />
              </>
            ),
          },
        ],
      },
    ],
    {
      initialEntries: [
        combined
          ? `/combined?date=${date}&view=day`
          : `/calendar?date=${date}&view=day&source=settings#calendar`,
      ],
    },
  )
  const view = render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  const change = (name: string, value: string) =>
    fireEvent.change(view.container.querySelector(`[name="${name}"]`)!, { target: { value } })
  const save = () => fireEvent.submit(screen.getByRole('form', { name: 'Настройки' }))
  return { ...view, client, router, state, requests, change, save }
}

describe('settings and calendar integration', () => {
  it('reloads recalculated intervals after saving timezone and regime, preserving date navigation', async () => {
    const page = setup()
    await screen.findByText('08:00–08:30 · выполнено')
    await userEvent.click(screen.getByRole('link', { name: 'К настройкам' }))
    await screen.findByDisplayValue('Анна')
    page.change('timezone', 'Europe/Moscow')
    page.change('work_start', '10:00')
    page.change('work_end', '20:00')
    page.change('wake_time', '09:00')
    page.save()
    await screen.findByText('Настройки сохранены')
    await userEvent.click(screen.getByRole('link', { name: 'К календарю' }))
    await screen.findByText('10:00–10:30 · выполнено')
    expect(screen.queryByText('08:00–08:30 · выполнено')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Выбрать дату')).toHaveValue(date)
    expect(page.router.state.location.hash).toBe('#calendar')
    expect(new URLSearchParams(page.router.state.location.search).get('source')).toBe('settings')
    await userEvent.click(screen.getByRole('button', { name: 'Следующий день' }))
    await screen.findByText('10:00–10:30 · выполнено')
    expect(screen.getByLabelText('Выбрать дату')).toHaveValue('2026-11-12')
    await act(() => page.router.navigate(-1))
    await screen.findByText('10:00–10:30 · выполнено')
    expect(screen.getByLabelText('Выбрать дату')).toHaveValue(date)
    await userEvent.click(screen.getByRole('radio', { name: 'Неделя' }))
    const heading = await screen.findByRole('button', { name: /Открыть день: .*11 ноября/ })
    await waitFor(() =>
      expect(
        within(heading.closest('section')!).getByRole('button', {
          name: /Разобрать почту.*10:00–10:30/,
        }),
      ).toBeVisible(),
    )
    expect(useSessionStore.getState().user).toMatchObject({
      workStart: '10:00',
      workEnd: '20:00',
      wakeTime: '09:00',
    })
  }, 15_000)
  it('cancels the old in-flight calendar response when settings are saved', async () => {
    const page = setup(true, true)
    await screen.findByDisplayValue('Анна')
    await waitFor(() => expect(page.state.signals).toHaveLength(1))
    page.change('work_start', '10:00')
    page.save()
    await screen.findByText('Настройки сохранены')
    expect(page.state.signals[0].aborted).toBe(true)
    await screen.findByText('10:00–10:30 · выполнено')
    await act(async () => page.state.release())
    expect(screen.queryByText('08:00–08:30 · выполнено')).not.toBeInTheDocument()
    expect(screen.getByText('10:00–10:30 · выполнено')).toBeVisible()
  })
  it('shows a refresh error after settings save and recovers without restoring old intervals', async () => {
    const page = setup()
    await screen.findByText('08:00–08:30 · выполнено')
    await userEvent.click(screen.getByRole('link', { name: 'К настройкам' }))
    await screen.findByDisplayValue('Анна')
    page.change('work_start', '10:00')
    page.save()
    await screen.findByText('Настройки сохранены')
    page.state.failRefresh = true
    await userEvent.click(screen.getByRole('link', { name: 'К календарю' }))
    await screen.findByText('Не удалось загрузить день')
    expect(screen.queryByText('08:00–08:30 · выполнено')).not.toBeInTheDocument()
    page.state.failRefresh = false
    await userEvent.click(screen.getByRole('button', { name: 'Повторить загрузку' }))
    await screen.findByText('10:00–10:30 · выполнено')
  })
})
