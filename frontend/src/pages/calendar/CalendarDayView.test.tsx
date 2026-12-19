import { act, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { calendarFixture, missingCalendarFixture } from '@/test/calendarFixture'
import { renderWithProviders } from '@/test/renderWithProviders'
import { useSessionStore } from '@/stores/session'
import { CalendarPage } from './CalendarPage'
import { CalendarDayView } from './CalendarDayView'

const now = new Date('2026-11-11T04:42:00Z')

function session() {
  useSessionStore.getState().signIn({
    accessToken: 'calendar-test',
    user: {
      name: 'Анна',
      birthDate: '2003-09-20',
      chronotype: 'lark',
      workStart: '08:00',
      workEnd: '18:00',
    },
  })
  useSessionStore.setState({ timezone: 'Asia/Yekaterinburg' })
}

function api(
  options: {
    failure?: boolean
    missing?: boolean
    empty?: boolean
    system?: boolean
    imported?: boolean
  } = {},
) {
  const state = calendarFixture()
  if (options.empty) {
    state.tasks = []
    state.schedule.slots = []
    state.response.days[0].free_windows = [
      { start_at: '2026-11-11T03:00:00Z', end_at: '2026-11-11T13:00:00Z' },
    ]
    Object.assign(state.response.occupancy, {
      capacity_min: 600,
      busy_min: 0,
      free_min: 600,
      load_factor: 0,
    })
  }
  if (options.system) {
    state.tasks = []
    state.schedule.slots = state.schedule.slots.filter((slot) => slot.kind !== 'task')
    state.response.days[0].free_windows = [
      { start_at: '2026-11-11T03:00:00Z', end_at: '2026-11-11T06:30:00Z' },
      { start_at: '2026-11-11T08:00:00Z', end_at: '2026-11-11T09:00:00Z' },
      { start_at: '2026-11-11T09:30:00Z', end_at: '2026-11-11T13:00:00Z' },
    ]
    Object.assign(state.response.occupancy, {
      capacity_min: 480,
      busy_min: 0,
      free_min: 480,
      load_factor: 0,
    })
  }
  const request = vi.fn<typeof fetch>(async (input) => {
    const url = new URL(String(input))
    const date = url.searchParams.get('date') ?? url.searchParams.get('from')!
    if (options.failure)
      return Response.json(
        { error: { code: 'INTERNAL_ERROR', message: 'Сервис временно недоступен' } },
        { status: 500 },
      )
    if (url.pathname.endsWith('/schedule/period')) {
      const period =
        options.missing || date !== state.date ? missingCalendarFixture(date) : state.response
      if (options.imported)
        Object.assign(period.days[0], {
          external_events: [
            {
              id: 'external',
              provider: 'google',
              title: 'Звонок',
              is_busy: true,
              start_at: date + 'T12:45:00Z',
              end_at: date + 'T13:00:00Z',
            },
          ],
        })
      return Response.json(period)
    }
    if (url.pathname.endsWith('/tasks'))
      return Response.json({
        items: date === state.date ? state.tasks : [],
        total: date === state.date ? state.tasks.length : 0,
        offset: 0,
        limit: 100,
      })
    throw new Error(`Unexpected request ${url.pathname}`)
  })
  vi.stubGlobal('fetch', request)
  return { state, request }
}

describe('calendar day schedule', () => {
  beforeEach(session)
  it.each([true, false])('opens an imported event when missing plan is %s', async (missing) => {
    api({ missing, imported: true })
    renderWithProviders(<CalendarDayView date="2026-11-11" now={now} />)
    const event = await screen.findByRole('button', { name: /Звонок.*17:45–18:00/ })
    expect(event.querySelector('img[data-provider-logo="google"]')).toBeInTheDocument()
    await userEvent.click(event)
    expect(screen.getByRole('dialog', { name: 'Звонок' })).toHaveTextContent('Google Календарь')
  })
  it('renders compact event rows, system blocks and current time without the former timeline', async () => {
    const { request } = api()
    renderWithProviders(<CalendarDayView date="2026-11-11" now={now} />)
    expect(await screen.findByRole('article', { name: /^Подготовка к экзамену/ })).toBeVisible()
    expect(screen.getByRole('article', { name: /^Разобрать почту/ })).toBeVisible()
    for (const label of ['Перерыв, прогулка', 'Обед', 'Отдых'])
      expect(screen.getByRole('article', { name: new RegExp(`^${label}`) })).toBeVisible()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Сейчас 09:42')).toBeVisible()
    expect(screen.getByText('7 задач · 6 ч запланировано')).toBeVisible()
    expect(screen.queryByLabelText('Занятость дня')).not.toBeInTheDocument()
    expect(screen.queryByText('поставлено алгоритмом')).not.toBeInTheDocument()
    expect(request.mock.calls.every(([, init]) => !init?.method || init.method === 'GET')).toBe(
      true,
    )
  })
  it('distinguishes an empty saved day from a missing plan', async () => {
    api({ empty: true })
    renderWithProviders(<CalendarDayView date="2026-11-11" now={now} />)
    expect(await screen.findByText('На этот день нет запланированных событий')).toBeVisible()
    expect(screen.queryByText(/План на этот день ещё не сохранён/)).not.toBeInTheDocument()
    expect(screen.queryByRole('article')).not.toBeInTheDocument()
  })
  it('retains system intervals even when there are no tasks', async () => {
    api({ system: true })
    renderWithProviders(<CalendarDayView date="2026-11-11" now={now} />)
    expect(await screen.findByRole('article', { name: /^Обед/ })).toBeVisible()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
  })
  it('does not present a missing plan as free time', async () => {
    api({ missing: true })
    renderWithProviders(<CalendarDayView date="2026-11-11" now={now} />)
    expect(await screen.findByText('План на этот день ещё не сохранён')).toBeVisible()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Занятость дня')).not.toBeInTheDocument()
  })
  it('retries a failed load', async () => {
    api({ failure: true })
    renderWithProviders(<CalendarDayView date="2026-11-11" now={now} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось загрузить день')
    api()
    await userEvent.click(screen.getByRole('button', { name: 'Повторить загрузку' }))
    expect(await screen.findByRole('article', { name: /^Подготовка к экзамену/ })).toBeVisible()
  })
  it('switches days without displaying the previous day under a new date', async () => {
    const { request } = api()
    const router = createMemoryRouter([{ path: '/calendar', element: <CalendarPage /> }], {
      initialEntries: ['/calendar?date=2026-11-11&view=day'],
    })
    renderWithProviders(<RouterProvider router={router} />)
    expect(await screen.findByRole('button', { name: /^Подготовка к экзамену/ })).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Следующий день' }))
    expect(screen.queryByRole('button', { name: /^Подготовка к экзамену/ })).not.toBeInTheDocument()
    expect(await screen.findByText('План на этот день ещё не сохранён')).toBeVisible()
    expect(request.mock.calls.some(([input]) => String(input).includes('from=2026-11-12'))).toBe(
      true,
    )
    await act(() => router.navigate(-1))
    expect(await screen.findByRole('button', { name: /^Подготовка к экзамену/ })).toBeVisible()
  })
})
