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

function api(options: { failure?: boolean; missing?: boolean; reference?: boolean } = {}) {
  const request = vi.fn<typeof fetch>(async (input) => {
    const url = new URL(String(input))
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

describe('calendar month view', () => {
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
  it('renders full weeks, three task previews and occupancy from saved plans', async () => {
    const request = api()
    renderMonth()
    expect(await screen.findByRole('meter', { name: /Занятость: .*11 ноября/ })).toHaveAttribute(
      'aria-valuenow',
      '75',
    )
    const grid = screen.getByRole('list', { name: 'Месячный календарь' })
    expect(grid.children).toHaveLength(42)
    expect(within(column(11)).getByRole('list').children).toHaveLength(3)
    expect(screen.getByRole('button', { current: 'date' })).toHaveAccessibleName(/11 ноября/)
    expect(screen.getByLabelText('Занятость месяца')).toHaveTextContent('Занято задачами 78 ч')
    expect(screen.getByLabelText('Занятость месяца')).toHaveTextContent('Свободно 62 ч')
    expect(
      request.mock.calls.filter(([url]) => String(url).includes('/schedule/period')),
    ).toHaveLength(1)
    expect(
      request.mock.calls.filter(([url]) => new URL(String(url)).pathname.endsWith('/tasks')),
    ).toHaveLength(2)
  })
  it('reveals all overflow tasks and closes the panel with Escape while restoring focus', async () => {
    api()
    renderMonth()
    const more = await screen.findByRole('button', { name: /Показать все задачи: .*11 ноября/ })
    await userEvent.click(more)
    expect(more).toHaveAttribute('aria-expanded', 'true')
    const panel = screen.getByRole('region', { name: 'Все задачи: 11 ноября 2026 г.' })
    expect(within(panel).getAllByRole('listitem')).toHaveLength(7)
    expect(within(panel).getByText(/Подготовить концепцию презентации/)).toBeVisible()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('region', { name: /Все задачи: 11 ноября/ })).not.toBeInTheDocument()
    expect(more).toHaveFocus()
    expect(more).toHaveAttribute('aria-expanded', 'false')
  })
  it('distinguishes an empty saved day from a missing plan', async () => {
    api()
    renderMonth()
    await screen.findByRole('meter', { name: /Занятость: .*11 ноября/ })
    expect(within(column(10)).getByText('Нет плана')).toBeVisible()
    expect(within(column(10)).queryByRole('meter')).not.toBeInTheDocument()
    expect(within(column(12)).getByRole('meter')).toHaveAttribute('aria-valuenow', '0')
    expect(within(column(12)).getByText('Нет задач')).toBeVisible()
  })
  it('opens the day from the expanded list and returns to the month through history', async () => {
    api()
    const router = createMemoryRouter([{ path: '/calendar', element: <CalendarPage /> }], {
      initialEntries: ['/calendar?date=2026-11-11&view=month&source=link#calendar'],
    })
    renderWithProviders(<RouterProvider router={router} />)
    await userEvent.click(
      await screen.findByRole('button', { name: /Показать все задачи: .*11 ноября/ }),
    )
    await userEvent.click(
      within(screen.getByRole('region', { name: /Все задачи: 11 ноября/ })).getByRole('button', {
        name: 'Открыть день',
      }),
    )
    expect(new URLSearchParams(router.state.location.search).get('view')).toBe('day')
    expect(new URLSearchParams(router.state.location.search).get('source')).toBe('link')
    expect(router.state.location.hash).toBe('#calendar')
    expect(await screen.findByRole('article', { name: /^Подготовка к экзамену/ })).toBeVisible()
    await act(() => router.navigate(-1))
    expect(await screen.findByRole('list', { name: 'Месячный календарь' })).toBeVisible()
  })
  it('opens an adjacent month date and switches months without stale previews', async () => {
    api()
    const router = createMemoryRouter([{ path: '/calendar', element: <CalendarPage /> }], {
      initialEntries: ['/calendar?date=2026-11-11&view=month'],
    })
    renderWithProviders(<RouterProvider router={router} />)
    await screen.findByRole('meter', { name: /Занятость: .*11 ноября/ })
    await userEvent.click(screen.getByRole('button', { name: 'Следующий месяц' }))
    expect(
      screen.queryByRole('button', { name: /Показать все задачи: .*11 ноября/ }),
    ).not.toBeInTheDocument()
    await screen.findByRole('meter', { name: /Занятость: .*11 декабря/ })
    await userEvent.click(screen.getByRole('button', { name: /Открыть день: .*30 ноября/ }))
    expect(new URLSearchParams(router.state.location.search).get('date')).toBe('2026-11-30')
    expect(new URLSearchParams(router.state.location.search).get('view')).toBe('day')
  })
  it('retries loading after an API error', async () => {
    api({ failure: true })
    renderMonth()
    expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось загрузить месяц')
    api()
    await userEvent.click(screen.getByRole('button', { name: 'Повторить загрузку месяца' }))
    expect(await screen.findByRole('meter', { name: /Занятость: .*11 ноября/ })).toBeVisible()
  })
  it('does not invent occupancy for an unsaved month', async () => {
    api({ missing: true })
    renderMonth()
    await screen.findByLabelText('Занятость месяца')
    expect(screen.queryByRole('meter')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Занятость месяца')).toHaveTextContent('Дней без плана: 30')
  })
  it('includes referenced tasks absent from the period list', async () => {
    api({ reference: true })
    renderMonth()
    const list = await within(column(11)).findByRole('list')
    expect(await within(list).findByRole('listitem', { name: /Разобрать почту/ })).toBeVisible()
  })
})
