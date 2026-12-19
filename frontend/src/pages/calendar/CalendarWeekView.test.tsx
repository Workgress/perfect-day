import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, MemoryRouter, RouterProvider } from 'react-router'
import { createBiorhythmDemoPoints } from '@/shared/fixtures/biorhythms'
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
  options: {
    periodError?: boolean
    withEvent?: boolean
    dayError?: string
    missingReference?: boolean
    bioError?: boolean
  } = {},
) {
  const request = vi.fn<typeof fetch>(async (input) => {
    const url = new URL(String(input))
    const from = url.searchParams.get('from')!,
      to = url.searchParams.get('to')!
    if (url.pathname.endsWith('/biorhythms')) {
      if (options.bioError)
        return Response.json(
          { error: { code: 'INTERNAL_ERROR', message: 'Unavailable' } },
          { status: 500 },
        )
      return Response.json({
        timezone: 'Asia/Yekaterinburg',
        algorithm_version: 'test-week',
        start: from,
        end: to,
        step: 'day',
        period: null,
        points: createBiorhythmDemoPoints(from, to),
      })
    }
    if (url.pathname.endsWith('/critical-days'))
      return Response.json({
        timezone: 'Asia/Yekaterinburg',
        algorithm_version: 'test-week',
        start: from,
        end: to,
        days: [
          {
            date: '2026-11-11',
            level: 1,
            kind: 'single',
            crossings: [{ cycle: 'emotional', at: '2026-11-11T12:00:00+05:00' }],
          },
        ].filter((day) => day.date >= from && day.date <= to),
      })
    if (url.pathname.endsWith('/schedule/period')) {
      if (options.periodError)
        return Response.json(
          { error: { code: 'INTERNAL_ERROR', message: 'Сервис недоступен' } },
          { status: 500 },
        )
      const { response } = calendarWeekFixture(from, to)
      if (options.withEvent) {
        Object.assign(response.days[1], {
          external_events: [
            {
              id: 'one',
              provider: 'google',
              title: 'Выезд',
              start_at: null,
              end_at: null,
              is_busy: true,
            },
            {
              id: 'two',
              provider: 'yandex',
              title: 'Звонок',
              start_at: '2026-11-10T12:45:00Z',
              end_at: '2026-11-10T13:00:00Z',
              is_busy: true,
            },
            {
              id: 'three',
              provider: 'google',
              title: 'Поздняя встреча',
              start_at: '2026-11-10T15:00:00Z',
              end_at: '2026-11-10T16:30:00Z',
              is_busy: true,
            },
          ],
        })
        const first = response.days[2].schedule!.slots[0]
        Object.assign(response.days[2], {
          external_events: [
            {
              id: 'four',
              provider: 'google',
              title: 'Совещание',
              start_at: first.start_at,
              end_at: first.end_at,
              is_busy: true,
            },
          ],
        })
      }
      return Response.json(response)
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
    <MemoryRouter>
      <CalendarWeekView
        dates={dates}
        selectedDate="2026-11-11"
        today="2026-11-11"
        onDaySelect={vi.fn()}
        now={new Date('2026-11-11T04:42:00Z')}
      />
    </MemoryRouter>,
  )
}

describe('calendar week view', () => {
  beforeEach(() => {
    useSessionStore.getState().signIn({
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
  it('places imported events on the weekly time axis even without a saved plan', async () => {
    api({ withEvent: true })
    renderWeek()
    const call = await screen.findByRole('button', { name: /Звонок.*17:45–18:00/ })
    const day = within(dayColumn('2026-11-10'))
    expect(day.getByRole('button', { name: /Открыть день/ })).not.toHaveTextContent('+')
    expect(day.queryByText('План не сохранён')).toBeNull()
    expect(day.getByRole('button', { name: /Выезд.*Весь день/ })).toBeVisible()
    expect(
      day
        .getByRole('button', { name: /Выезд.*Весь день/ })
        .querySelector('img[data-provider-logo="google"]'),
    ).toBeInTheDocument()
    expect(call.querySelector('img[data-provider-logo="yandex"]')).toBeInTheDocument()
    expect(call.closest('li')).toHaveStyle({ top: '704px', height: '14px' })
    const evening = day.getByRole('button', { name: /Поздняя встреча.*20:00–21:30/ })
    expect(evening.closest('li')).toHaveStyle({ top: '866px', height: '104px' })
    expect(screen.getByText('22:00')).toBeInTheDocument()
    await userEvent.click(call)
    expect(screen.getByRole('dialog', { name: 'Звонок' })).toHaveTextContent('Яндекс Календарь')
    await userEvent.keyboard('{Escape}')
    expect(call).toHaveFocus()
  })

  it('keeps an imported event beside a simultaneous planned task', async () => {
    api({ withEvent: true })
    renderWeek()
    const meeting = await screen.findByRole('button', { name: /^Совещание/ })
    const task = within(dayColumn('2026-11-11')).getByRole('article', { name: /^Разобрать почту/ })
    expect(meeting.closest('li')!.style.top).toBe(task.closest('li')!.style.top)
    expect(meeting.closest('li')!.style.left).toContain('50%')
    expect(task.closest('li')!.style.right).toContain('50%')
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
    expect(within(dayColumn('2026-11-12')).getByText('0 ч')).toBeVisible()
    expect(within(dayColumn('2026-11-10')).getByLabelText(/Занятость:/)).toHaveTextContent('—')
  })
  it('opens a selected day and preserves the week in browser history', async () => {
    api()
    const router = createMemoryRouter([{ path: '/calendar', element: <CalendarPage /> }], {
      initialEntries: ['/calendar?date=2026-11-11&view=week&source=link#calendar'],
    })
    renderWithProviders(<RouterProvider router={router} />)
    await screen.findByRole('button', { name: /^Подготовка к экзамену · 2026-11-11/ })
    expect(screen.queryByText(/Часовой пояс профиля:/)).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('9–15 ноября')
    expect(screen.getByText(/46-я неделя/)).toHaveTextContent('18 ч в плане')
    await userEvent.click(screen.getByRole('button', { name: /Открыть день: .*13 ноября/ }))
    expect(new URLSearchParams(router.state.location.search).get('date')).toBe('2026-11-13')
    expect(new URLSearchParams(router.state.location.search).get('view')).toBe('day')
    expect(new URLSearchParams(router.state.location.search).get('source')).toBe('link')
    expect(router.state.location.hash).toBe('#calendar')
    expect(
      await screen.findByRole('button', { name: /^Подготовка к экзамену · 2026-11-13/ }),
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
  it('uses the shared hourly scale and keeps the current-time marker in today only', async () => {
    api()
    renderWeek()
    const event = await screen.findByRole('article', {
      name: /^Подготовка к экзамену · 2026-11-11/,
    })
    expect(event.closest('li')).toHaveStyle({ top: '146px', height: '104px' })
    const short = within(dayColumn('2026-11-11')).getByRole('article', { name: /^Разобрать почту/ })
    expect(short.closest('li')).toHaveStyle({ top: '2px', height: '32px' })
    const marker = screen.getByLabelText('Сейчас 09:42')
    expect(marker.closest('section')).toHaveAttribute('data-today', 'true')
    expect(screen.getByText('19:00')).toBeInTheDocument()
  })
  it('loads daily cycle readings and links critical dates to their forecast', async () => {
    api()
    renderWeek()
    const column = dayColumn('2026-11-11')
    expect(await within(column).findByLabelText(/^Физический: .*%/)).toHaveTextContent(/^\+?\d+$/)
    expect(
      await within(column).findByRole('link', { name: /Отметка у нуля · эмоциональный цикл/ }),
    ).toHaveAttribute('href', '/biorhythms?period=week&date=2026-11-11')
  })
  it('retries failed biorhythm reads while keeping schedule events visible', async () => {
    api({ bioError: true })
    renderWeek()
    expect(await screen.findByText('Не удалось загрузить биоритмы недели.')).toBeVisible()
    expect(
      await screen.findByRole('article', { name: /^Подготовка к экзамену · 2026-11-11/ }),
    ).toBeVisible()
    api()
    await userEvent.click(screen.getByRole('button', { name: 'Повторить загрузку биоритмов' }))
    expect(await within(dayColumn('2026-11-11')).findByLabelText(/^Физический: .*%/)).toBeVisible()
  })
})
