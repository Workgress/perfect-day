import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { calendarWeekFixture, calendarWeekDayFixture } from '@/test/calendarWeekFixture'
import { renderWithProviders } from '@/test/renderWithProviders'
import { useSessionStore } from '@/stores/session'
import { CalendarPage } from './CalendarPage'
import { CalendarTaskPage, CalendarEditTaskPage } from './CalendarTaskPage'

const date = '2026-11-11'
const original = calendarWeekDayFixture(date).tasks[0]
const failure = (code = 'INTERNAL_ERROR', status = 500) =>
  Response.json({ error: { code, message: code, details: {} } }, { status })

function api() {
  let task = { ...original }
  const state = { failRead: false, failWrite: false, failPeriod: false, conflict: false }
  const request = vi.fn<typeof fetch>(async (input, init) => {
    const url = new URL(String(input))
    if (url.pathname.endsWith('/schedule/period')) {
      if (state.failPeriod) return failure()
      return Response.json(
        calendarWeekFixture(url.searchParams.get('from')!, url.searchParams.get('to')!).response,
      )
    }
    if (url.pathname.endsWith('/tasks')) {
      const tasks = url.searchParams.has('date')
        ? calendarWeekDayFixture(url.searchParams.get('date')!).tasks
        : calendarWeekFixture(
            url.searchParams.get('from')!,
            url.searchParams.get('to')!,
          ).fixtures.flatMap((day) => day.tasks)
      const offset = Number(url.searchParams.get('offset') ?? 0)
      return Response.json({
        items: tasks
          .slice(offset, offset + 100)
          .map((value) => (value.id === task.id ? task : value)),
        total: tasks.length,
        offset,
        limit: 100,
      })
    }
    if (url.pathname.endsWith(task.id)) {
      if (init?.method === 'PATCH') {
        if (state.failWrite) return failure()
        if (state.conflict) {
          state.conflict = false
          task = { ...task, title: 'Изменено в другом окне', version: task.version + 1 }
          return failure('TASK_VERSION_CONFLICT', 409)
        }
        task = { ...task, ...JSON.parse(String(init.body)), version: task.version + 1 }
      } else if (state.failRead) return failure('TASK_NOT_FOUND', 404)
      return Response.json(task)
    }
    throw new Error(`Unexpected request ${url.pathname}`)
  })
  vi.stubGlobal('fetch', request)
  return { state, request }
}

function setup(view = 'day', direct = false) {
  useSessionStore.getState().signIn({
    accessToken: 'calendar-edit-test',
    user: {
      name: 'Анна',
      birthDate: '2003-09-20',
      chronotype: 'lark',
      workStart: '08:00',
      workEnd: '18:00',
    },
  })
  useSessionStore.setState({ timezone: 'Asia/Yekaterinburg' })
  const search = `?date=${date}&view=${view}&source=link`
  const router = createMemoryRouter(
    [
      {
        path: '/calendar',
        element: <CalendarPage />,
        children: [
          { path: 'tasks/:taskId', element: <CalendarTaskPage /> },
          { path: 'tasks/:taskId/edit', element: <CalendarEditTaskPage /> },
        ],
      },
    ],
    { initialEntries: [`/calendar${direct ? `/tasks/${original.id}` : ''}${search}#calendar`] },
  )
  renderWithProviders(<RouterProvider router={router} />)
  return { router, search }
}

async function open() {
  const trigger = await screen.findByRole('button', { name: new RegExp(`^${original.title}`) })
  await userEvent.click(trigger)
  return screen.findByRole('dialog', { name: original.title })
}

async function edit() {
  await userEvent.click(await screen.findByRole('button', { name: 'Изменить' }))
  const input = await screen.findByRole('textbox', { name: 'Название' })
  fireEvent.change(input, { target: { value: 'Обновлённая задача' } })
}

describe('calendar task editing', () => {
  it.each(['day', 'week'])(
    'opens, edits and refreshes the %s calendar while retaining navigation',
    async (view) => {
      const { request } = api()
      const { router, search } = setup(view)
      const dialog = await open()
      expect(await within(dialog).findByText(/11 ноября ·/)).toBeVisible()
      await edit()
      await userEvent.click(screen.getByRole('button', { name: 'Сохранить изменения' }))
      await waitFor(() => expect(screen.getByText('Изменения сохранены.')).toBeVisible())
      expect(await screen.findByRole('dialog', { name: 'Обновлённая задача' })).toBeVisible()
      const writes = request.mock.calls.filter(([, init]) => init?.method === 'PATCH')
      expect(writes).toHaveLength(1)
      expect(JSON.parse(String(writes[0][1]?.body))).toEqual({
        title: 'Обновлённая задача',
        version: original.version,
      })
      await userEvent.click(screen.getByRole('button', { name: 'Закрыть' }))
      expect(router.state.location.pathname).toBe('/calendar')
      expect(router.state.location.search).toBe(search)
      expect(router.state.location.hash).toBe('#calendar')
      expect(await screen.findByRole('button', { name: /^Обновлённая задача/ })).toBeVisible()
      expect(document.body.style.overflow).not.toBe('hidden')
    },
    10000,
  )

  it('opens a day from the month, opens a task, and returns through history', async () => {
    api()
    const { router } = setup('month')
    await userEvent.click(await screen.findByRole('button', { name: /Открыть день: .*11 ноября/ }))
    const trigger = await screen.findByRole('button', { name: new RegExp(`^${original.title}`) })
    await userEvent.click(trigger)
    await screen.findByRole('dialog', { name: original.title })
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(router.state.location.pathname).toBe('/calendar'))
    expect(trigger).toHaveFocus()
    await act(() => router.navigate(-1))
    expect(await screen.findByRole('list', { name: 'Месячный календарь' })).toBeVisible()
  })

  it('keeps the draft after a failed save and retries explicitly', async () => {
    const { state, request } = api()
    state.failWrite = true
    setup()
    await open()
    await edit()
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить изменения' }))
    await screen.findByRole('alert')
    expect(screen.getByRole('textbox', { name: 'Название' })).toHaveValue('Обновлённая задача')
    expect(request.mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(1)
    state.failWrite = false
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить изменения' }))
    await waitFor(() => expect(screen.getByText('Изменения сохранены.')).toBeVisible())
  })

  it('recovers a version conflict through the existing editor', async () => {
    const { state, request } = api()
    state.conflict = true
    setup()
    await open()
    await edit()
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить изменения' }))
    await screen.findByText(/Задача изменилась. Актуальная версия:/)
    expect(screen.getByRole('textbox', { name: 'Название' })).toHaveValue('Обновлённая задача')
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить мои изменения' }))
    await waitFor(() => expect(screen.getByText('Изменения сохранены.')).toBeVisible())
    const writes = request.mock.calls.filter(([, init]) => init?.method === 'PATCH')
    expect(JSON.parse(String(writes[1][1]?.body)).version).toBe(original.version + 1)
  })

  it('retries unavailable task details and closes a direct link back to its calendar', async () => {
    const { state } = api()
    state.failRead = true
    const { router } = setup('month', true)
    expect(await screen.findByText('Задача удалена или недоступна.')).toBeVisible()
    state.failRead = false
    await userEvent.click(screen.getByRole('button', { name: 'Повторить загрузку задачи' }))
    await screen.findByRole('dialog', { name: original.title })
    await userEvent.click(screen.getByRole('button', { name: 'Закрыть' }))
    expect(router.state.location.pathname).toBe('/calendar')
    expect(router.state.location.search).toContain('view=month')
  })

  it('handles a failed calendar refresh after a successful save', async () => {
    const { state } = api()
    setup()
    await open()
    await edit()
    state.failPeriod = true
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить изменения' }))
    await screen.findByText('Изменения сохранены.')
    await userEvent.click(screen.getByRole('button', { name: 'Закрыть' }))
    expect(await screen.findByText('Не удалось загрузить день')).toBeVisible()
    state.failPeriod = false
    await userEvent.click(screen.getByRole('button', { name: 'Повторить загрузку' }))
    expect(await screen.findByRole('button', { name: /^Обновлённая задача/ })).toBeVisible()
  })

  it('cancels editing without saving and supports browser back and forward', async () => {
    const { request } = api()
    const { router } = setup()
    await open()
    await edit()
    await userEvent.click(screen.getByRole('button', { name: 'Отмена' }))
    await screen.findByRole('dialog', { name: original.title })
    expect(request.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false)
    await act(() => router.navigate(-1))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await act(() => router.navigate(1))
    expect(await screen.findByRole('dialog', { name: original.title })).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Закрыть' }))
    expect(router.state.location.pathname).toBe('/calendar')
  })
})
