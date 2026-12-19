import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { calendarWeekFixture, calendarWeekDayFixture } from '@/test/calendarWeekFixture'
import { missingCalendarFixture } from '@/test/calendarFixture'
import { renderWithProviders } from '@/test/renderWithProviders'
import { useSessionStore } from '@/stores/session'
import { CalendarMonthView } from './CalendarMonthView'
import { CalendarPage } from './CalendarPage'
import { calendarDates } from './calendarNavigation'

const dates = calendarDates('2026-11-11', 'month')
const column = (day: number) =>
  screen.getByRole('button', { name: new RegExp(`Открыть день: .* ${day} ноября`) }).closest('li')!

function api(
  options: {
    failure?: boolean
    missing?: boolean
    reference?: boolean
    criticalDate?: string
    withEvent?: boolean
  } = {},
) {
  const criticalDate = options.criticalDate ?? '2026-11-11'
  const request = vi.fn<typeof fetch>(async (input) => {
    const url = new URL(String(input))
    if (url.pathname.endsWith('/critical-days'))
      return Response.json({
        timezone: 'Asia/Yekaterinburg',
        algorithm_version: 'test',
        start: url.searchParams.get('from'),
        end: url.searchParams.get('to'),
        days: [
          {
            date: criticalDate,
            level: 1,
            kind: 'single',
            crossings: [{ cycle: 'emotional', at: `${criticalDate}T12:00:00+05:00` }],
          },
        ].filter(
          (day) =>
            day.date >= url.searchParams.get('from')! && day.date <= url.searchParams.get('to')!,
        ),
      })
    if (options.failure)
      return Response.json(
        { error: { code: 'INTERNAL_ERROR', message: 'Сервис недоступен' } },
        { status: 500 },
      )
    if (url.pathname.endsWith('/schedule/period')) {
      const { response } = calendarWeekFixture(
        url.searchParams.get('from')!,
        url.searchParams.get('to')!,
      )
      if (options.missing) {
        response.days = response.days.map((day) => missingCalendarFixture(day.date).days[0])
        response.saved_days = 0
        response.missing_days = response.days.length
        response.occupancy = null
      }
      if (options.withEvent)
        Object.assign(
          response.days.find((day) => day.date === '2026-11-10')!,
          {
            external_events: [
              {
                id: 'one',
                provider: 'yandex',
                title: 'Выезд',
                start_at: null,
                end_at: null,
                is_busy: true,
              },
            ],
          },
        )
      return Response.json(response)
    }
    if (url.pathname.endsWith('/tasks')) {
      let tasks = url.searchParams.has('date')
        ? calendarWeekDayFixture(url.searchParams.get('date')!).tasks
        : calendarWeekFixture(
            url.searchParams.get('from')!,
            url.searchParams.get('to')!,
          ).fixtures.flatMap((day) => day.tasks)
      if (options.reference)
        tasks = tasks.filter((task) => task.id !== calendarWeekDayFixture('2026-11-11').tasks[0].id)
      const offset = Number(url.searchParams.get('offset') ?? 0)
      return Response.json({
        items: tasks.slice(offset, offset + 100),
        total: tasks.length,
        offset,
        limit: 100,
      })
    }
    const task = calendarWeekDayFixture('2026-11-11').tasks.find((task) =>
      url.pathname.endsWith(task.id),
    )
    if (task) return Response.json(task)
    throw new Error(`Unexpected request ${url.pathname}`)
  })
  vi.stubGlobal('fetch', request)
  return request
}

function renderMonth() {
  return renderWithProviders(
    <CalendarMonthView
      dates={dates}
      selectedDate="2026-11-11"
      today="2026-11-11"
      onDaySelect={vi.fn()}
    />,
  )
}

describe('compact calendar month', () => {
  beforeEach(() => {
    useSessionStore.getState().signIn({
      accessToken: 'month-test',
      user: {
        name: 'Анна',
        birthDate: '2003-09-20',
        chronotype: 'lark',
        workStart: '08:00',
        workEnd: '18:00',
      },
    })
    useSessionStore.setState({ timezone: 'Asia/Yekaterinburg' })
  })
  it('renders only the current month with task and zero-crossing indicators', async () => {
    const request = api()
    renderMonth()
    const day = await screen.findByRole('button', {
      name: /11 ноября.*Есть задачи: 7.*эмоциональный цикл/,
    })
    expect(day).toHaveAttribute('aria-current', 'date')
    expect(day.closest('li')).toHaveAttribute('data-selected', 'true')
    const grid = screen.getByRole('list', { name: 'Месячный календарь' })
    expect(grid.children).toHaveLength(42)
    expect(within(grid).getAllByRole('button')).toHaveLength(30)
    expect(screen.queryByRole('meter')).not.toBeInTheDocument()
    expect(screen.queryByText(/Подготовка к экзамену/)).not.toBeInTheDocument()
    expect(screen.getByLabelText('Обозначения календаря')).toHaveTextContent(
      'Есть задачиОтметка у нуля',
    )
    expect(
      request.mock.calls.filter(([url]) => String(url).includes('/schedule/period')),
    ).toHaveLength(1)
    expect(
      request.mock.calls.filter(([url]) => new URL(String(url)).pathname.endsWith('/tasks')),
    ).toHaveLength(2)
  })
  it('marks dates with an imported event and no tasks', async () => {
    api({ withEvent: true })
    renderMonth()
    const date = await screen.findByRole('button', { name: /10 ноября.*Событий календаря — 1/ })
    expect(date.querySelector('img[data-provider-logo="yandex"]')).toBeInTheDocument()
    await screen.findByText('Есть задачи или события')
    expect(date).not.toHaveAttribute('data-muted')
  })

  it('leaves days without tasks muted, without adding empty-state boxes', async () => {
    api()
    renderMonth()
    await screen.findByRole('button', { name: /11 ноября.*Есть задачи: 7/ })
    expect(within(column(10)).getByRole('button')).toHaveAttribute('data-muted', 'true')
    expect(within(column(12)).getByRole('button')).toHaveAttribute('data-muted', 'true')
    expect(screen.queryByText('Нет плана')).not.toBeInTheDocument()
    expect(screen.queryByText('Нет задач')).not.toBeInTheDocument()
  })
  it('marks a zero crossing even when the day has no tasks', async () => {
    api({ criticalDate: '2026-11-12' })
    renderMonth()
    const day = await screen.findByRole('button', {
      name: /12 ноября.*Нет задач.*эмоциональный цикл/,
    })
    expect(day).not.toHaveAttribute('data-muted', 'true')
  })
  it('opens a selected day and returns to the month through browser history', async () => {
    api()
    const router = createMemoryRouter([{ path: '/calendar', element: <CalendarPage /> }], {
      initialEntries: ['/calendar?date=2026-11-11&view=month&source=link#calendar'],
    })
    renderWithProviders(<RouterProvider router={router} />)
    const day = await screen.findByRole('button', {
      name: /Открыть день: .*11 ноября.*Есть задачи: 7/,
    })
    day.focus()
    await userEvent.keyboard('{Enter}')
    expect(new URLSearchParams(router.state.location.search).get('view')).toBe('day')
    expect(new URLSearchParams(router.state.location.search).get('source')).toBe('link')
    expect(router.state.location.hash).toBe('#calendar')
    expect(await screen.findByRole('button', { name: /^Подготовка к экзамену/ })).toBeVisible()
    expect(
      await screen.findByRole('link', { name: /Отметка у нуля · эмоциональный цикл/ }),
    ).toHaveAttribute('href', '/biorhythms?period=week&date=2026-11-11')
    await act(() => router.navigate(-1))
    expect(await screen.findByRole('list', { name: 'Месячный календарь' })).toBeVisible()
  })
  it('switches months without retaining previous task and critical markers', async () => {
    api()
    const router = createMemoryRouter([{ path: '/calendar', element: <CalendarPage /> }], {
      initialEntries: ['/calendar?date=2026-11-11&view=month'],
    })
    renderWithProviders(<RouterProvider router={router} />)
    await screen.findByRole('button', { name: /11 ноября.*эмоциональный цикл/ })
    await userEvent.click(screen.getByRole('button', { name: 'Следующий месяц' }))
    expect(screen.queryByRole('button', { name: /11 ноября/ })).not.toBeInTheDocument()
    expect(
      await screen.findByRole('button', { name: /11 декабря.*Есть задачи: 7/ }),
    ).not.toHaveAccessibleName(/эмоциональный цикл/)
  })
  it('retries calendar errors without pretending tasks are absent', async () => {
    api({ failure: true })
    renderMonth()
    expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось загрузить месяц')
    expect(screen.getByRole('button', { name: /Открыть день: .*11 ноября/ })).toHaveAccessibleName(
      /Задачи не загружены/,
    )
    api()
    await userEvent.click(screen.getByRole('button', { name: 'Повторить загрузку месяца' }))
    expect(await screen.findByRole('button', { name: /11 ноября.*Есть задачи: 7/ })).toBeVisible()
  })
  it('keeps task dots when no schedule has been saved', async () => {
    api({ missing: true })
    renderMonth()
    expect(await screen.findByRole('button', { name: /11 ноября.*Есть задачи: 7/ })).toBeVisible()
    expect(screen.queryByRole('meter')).not.toBeInTheDocument()
  })
  it('includes tasks referenced by the schedule but absent from the period list', async () => {
    const request = api({ reference: true })
    renderMonth()
    expect(await screen.findByRole('button', { name: /11 ноября.*Есть задачи: 7/ })).toBeVisible()
    expect(
      request.mock.calls.some(([url]) =>
        String(url).endsWith(calendarWeekDayFixture('2026-11-11').tasks[0].id),
      ),
    ).toBe(true)
  })
})
