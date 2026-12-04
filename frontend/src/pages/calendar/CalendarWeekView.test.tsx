import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { calendarWeekFixture, calendarWeekDayFixture } from '@/test/calendarWeekFixture'
import { renderWithProviders } from '@/test/renderWithProviders'
import { useSessionStore } from '@/stores/session'
import { CalendarWeekView } from './CalendarWeekView'
import { CalendarPage } from './CalendarPage'
import { calendarDates } from './calendarNavigation'

const dates = calendarDates('2026-11-11', 'week')
const dayColumn = (date: string) =>
  screen
    .getByRole('button', { name: new RegExp(`Открыть день: .*${Number(date.slice(8))} ноября`) })
    .closest('section')!

function api(
  options: { periodError?: boolean; dayError?: string; missingReference?: boolean } = {},
) {
  const request = vi.fn<typeof fetch>(async (input) => {
    const url = new URL(String(input))
    if (url.pathname.endsWith('/schedule/period')) {
      if (options.periodError)
        return Response.json(
          { error: { code: 'INTERNAL_ERROR', message: 'Сервис недоступен' } },
          { status: 500 },
        )
      return Response.json(
        calendarWeekFixture(url.searchParams.get('from')!, url.searchParams.get('to')!).response,
      )
    }
    if (url.pathname.endsWith('/tasks')) {
      const date = url.searchParams.get('date')!
      if (date === options.dayError)
        return Response.json(
          { error: { code: 'INTERNAL_ERROR', message: 'Сервис недоступен' } },
          { status: 500 },
        )
      const { tasks } = calendarWeekDayFixture(date)
      const items = options.missingReference && date === '2026-11-11' ? tasks.slice(1) : tasks
      return Response.json({ items, total: items.length, offset: 0, limit: 100 })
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

function renderWeek() {
  return renderWithProviders(
    <CalendarWeekView
      dates={dates}
      selectedDate="2026-11-11"
      today="2026-11-11"
      onDaySelect={vi.fn()}
    />,
  )
}

describe('calendar week view', () => {
  beforeEach(() => {
    useSessionStore
      .getState()
      .signIn({
        accessToken: 'week-test',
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
  it('shows seven day columns with tasks, system blocks and free intervals in chronological order', async () => {
    const request = api()
    renderWeek()
    expect(
      await screen.findByRole('article', { name: /^Подготовка к экзамену · 2026-11-11/ }),
    ).toBeVisible()
    expect(screen.getAllByRole('button', { name: /^Открыть день:/ })).toHaveLength(7)
    const column = dayColumn('2026-11-11')
    const items = within(column).getAllByRole('article')
    expect(items[0]).toHaveAccessibleName(/^Разобрать почту/)
    expect(items[2]).toHaveAccessibleName(/^Свободно. 09:30–10:00/)
    expect(within(column).getByRole('article', { name: /^Обед/ })).toBeVisible()
    expect(within(column).getAllByRole('article', { name: /^Свободно/ })).toHaveLength(3)
    expect(screen.getByRole('button', { current: 'date' })).toHaveAccessibleName(/11 ноября/)
    expect(
      request.mock.calls.filter(([url]) => String(url).includes('/schedule/period')),
    ).toHaveLength(1)
    expect(request.mock.calls.every(([, init]) => !init?.method || init.method === 'GET')).toBe(
      true,
    )
  })
  it('distinguishes a missing plan from an empty saved day', async () => {
    api()
    renderWeek()
    await screen.findByRole('article', { name: /^Подготовка к экзамену · 2026-11-11/ })
    expect(within(dayColumn('2026-11-10')).getByText('План не сохранён')).toBeVisible()
    expect(within(dayColumn('2026-11-10')).queryByRole('article')).not.toBeInTheDocument()
    expect(
      within(dayColumn('2026-11-12')).getAllByRole('article', { name: /^Свободно/ }),
    ).toHaveLength(2)
    expect(within(dayColumn('2026-11-12')).getByText('Занято 0 мин')).toBeVisible()
    expect(screen.getByLabelText('Занятость недели')).toHaveTextContent('Дней без плана: 3')
  })
  it('opens a selected day and preserves the week in browser history', async () => {
    api()
    const router = createMemoryRouter([{ path: '/calendar', element: <CalendarPage /> }], {
      initialEntries: ['/calendar?date=2026-11-11&view=week&source=link#calendar'],
    })
    renderWithProviders(<RouterProvider router={router} />)
    await screen.findByRole('article', { name: /^Подготовка к экзамену · 2026-11-11/ })
    await userEvent.click(screen.getByRole('button', { name: /Открыть день: .*13 ноября/ }))
    expect(new URLSearchParams(router.state.location.search).get('date')).toBe('2026-11-13')
    expect(new URLSearchParams(router.state.location.search).get('view')).toBe('day')
    expect(new URLSearchParams(router.state.location.search).get('source')).toBe('link')
    expect(router.state.location.hash).toBe('#calendar')
    expect(
      await screen.findByRole('article', { name: /^Подготовка к экзамену · 2026-11-13/ }),
    ).toBeVisible()
    await act(() => router.navigate(-1))
    expect(await screen.findByRole('button', { name: /Открыть день: .*11 ноября/ })).toBeVisible()
    expect(screen.getByRole('radio', { name: 'Неделя' })).toHaveAttribute('aria-checked', 'true')
  })
  it('retries a failed week request', async () => {
    api({ periodError: true })
    renderWeek()
    expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось загрузить неделю')
    api()
    await userEvent.click(screen.getByRole('button', { name: 'Повторить загрузку недели' }))
    expect(
      await screen.findByRole('article', { name: /^Подготовка к экзамену · 2026-11-11/ }),
    ).toBeVisible()
  })
  it('keeps other days visible when one task list fails and allows retrying that day', async () => {
    api({ dayError: '2026-11-13' })
    renderWeek()
    expect(
      await screen.findByRole('article', { name: /^Подготовка к экзамену · 2026-11-11/ }),
    ).toBeVisible()
    const failed = dayColumn('2026-11-13')
    expect(await within(failed).findByRole('alert')).toHaveTextContent(
      'Не удалось загрузить задачи',
    )
    api()
    await userEvent.click(within(failed).getByRole('button', { name: 'Повторить' }))
    expect(
      await within(failed).findByRole('article', { name: /^Подготовка к экзамену/ }),
    ).toBeVisible()
  })
  it('loads referenced tasks absent from the date list', async () => {
    const request = api({ missingReference: true })
    renderWeek()
    expect(
      await screen.findByRole('article', { name: /^Разобрать почту · 2026-11-11/ }),
    ).toBeVisible()
    expect(request.mock.calls.some(([input]) => String(input).includes('/tasks/'))).toBe(true)
  })
})
