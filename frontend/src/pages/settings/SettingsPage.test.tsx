import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { settingsFixture } from '@/test/settingsFixture'
import { BIORHYTHM_SNAPSHOT_FIXTURE } from '@/shared/fixtures/biorhythms'
import { useSessionStore } from '@/stores/session'
import { SettingsPage } from './SettingsPage'

function setup(withEmail = true) {
  let document = settingsFixture()
  if (!withEmail) document.email = null
  const state = {
    failRead: false,
    failWrite: 0,
    deferred: false,
    release: () => {},
    signal: undefined as AbortSignal | undefined,
  }
  const writes: Record<string, unknown>[] = []
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    const path = new URL(String(input)).pathname
    if (path.endsWith('/calendar-integrations'))
      return Response.json([
        { provider: 'google', status: 'not_configured' },
        { provider: 'yandex', status: 'disconnected' },
      ])
    if (path.endsWith('/auth/methods'))
      return Response.json({
        email: document.email,
        email_verified: withEmail,
        has_password: withEmail,
        available: ['vk', 'yandex'],
        providers: ['vk'],
      })
    if (path.endsWith('/auth/email/link')) return Response.json({ message: 'ok' }, { status: 202 })
    if (path.endsWith('/biorhythms/now'))
      return Response.json({ ...BIORHYTHM_SNAPSHOT_FIXTURE, timezone: document.profile.timezone })
    if (path.endsWith('/me/profile')) {
      const patch = JSON.parse(String(init?.body))
      writes.push(patch)
      state.signal = init?.signal ?? undefined
      if (state.deferred)
        await new Promise<void>((resolve) => {
          state.release = resolve
        })
      if (state.failWrite)
        return Response.json(
          {
            error: {
              code: state.failWrite === 409 ? 'PROFILE_SCHEDULE_CONFLICT' : 'INTERNAL_ERROR',
              message:
                state.failWrite === 409
                  ? 'Новый режим несовместим с закреплением или сохранённой историей'
                  : 'Сервис временно недоступен',
              details: { planned_date: '2026-12-04' },
            },
          },
          { status: state.failWrite },
        )
      const { display_name, ...profile } = patch
      document = {
        ...document,
        display_name: Object.hasOwn(patch, 'display_name') ? display_name : document.display_name,
        profile: { ...document.profile, ...profile },
      }
      return Response.json(document)
    }
    if (path.endsWith('/me'))
      return state.failRead
        ? Response.json({ error: { code: 'NOT_FOUND', message: 'Не найдено' } }, { status: 404 })
        : Response.json(document)
    throw new Error(`Unexpected request ${path}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  useSessionStore.getState().signIn({
    accessToken: 'settings-test',
    user: { id: document.id, name: 'Анна', birthDate: '2003-09-20', chronotype: 'lark' },
  })
  useSessionStore.getState().applyProfile(document)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={client}>
      <SettingsPage />
    </QueryClientProvider>,
  )
  const field = (name: string) =>
    view.container.querySelector(`[name="${name}"]`) as HTMLInputElement
  const change = (name: string, value: string) =>
    fireEvent.change(field(name), { target: { value } })
  const save = () => fireEvent.submit(screen.getByRole('form', { name: 'Настройки' }))
  return { ...view, client, state, writes, fetchMock, field, change, save }
}

describe('settings forms', () => {
  it('lets VK users add an email without a profile patch or disconnecting their only login', async () => {
    const page = setup(false)
    const email = await screen.findByRole('textbox', { name: 'Email' })
    expect(screen.queryByRole('button', { name: 'Отключить VK ID' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Подключить Яндекс ID' })).toBeEnabled()
    fireEvent.change(email, { target: { value: 'new@example.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Добавить почту' }))
    expect(await screen.findByText(/Откройте ссылку из письма/)).toBeVisible()
    const call = page.fetchMock.mock.calls.find(([url]) => String(url).endsWith('/auth/email/link'))
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ email: 'new@example.com' })
    expect(page.writes).toEqual([])
  })
  it('updates birth data, timezone and chronotype without overwriting the regime', async () => {
    const page = setup()
    await screen.findByDisplayValue('Анна')
    page.change('birth_date', '2001-02-28')
    page.change('birth_time', '12:37')
    page.change('timezone', 'Europe/Moscow')
    fireEvent.click(screen.getByRole('radio', { name: /Сова/ }))
    page.save()
    await screen.findByText('Настройки сохранены')
    expect(page.writes[0]).toEqual({
      birth_date: '2001-02-28',
      birth_time: '12:37:00',
      timezone: 'Europe/Moscow',
      chronotype: 'owl',
    })
    expect(useSessionStore.getState()).toMatchObject({
      timezone: 'Europe/Moscow',
      user: { chronotype: 'owl', birthDate: '2001-02-28', birthTime: '12:37', workStart: '08:00' },
    })
  }, 15_000)
  it('loads settings sections and saves only changed profile fields automatically', async () => {
    const page = setup()
    await screen.findByDisplayValue('Анна')
    for (const name of ['Аккаунт', 'Режим дня', 'Биоритмы'])
      expect(screen.getByRole('region', { name })).toBeVisible()
    page.change('display_name', 'Анна Петрова')
    await waitFor(() => expect(page.writes).toEqual([{ display_name: 'Анна Петрова' }]), {
      timeout: 2500,
    })
    await screen.findByText('Настройки сохранены')
    expect(useSessionStore.getState().user?.name).toBe('Анна Петрова')
    expect(screen.getByDisplayValue('anna@example.com')).toHaveAttribute('readonly')
  })
  it('saves regime and lunch and refreshes calendar data', async () => {
    const page = setup()
    await screen.findByDisplayValue('Анна')
    const generation = useSessionStore.getState().generation
    page.client.setQueryData(['schedule', generation, 'calendar-day', '2026-12-04'], {
      stale: false,
    })
    page.change('wake_time', '06:45')
    const lunch = page.container.querySelector('details')!
    fireEvent.click(lunch.querySelector('summary')!)
    page.change('lunch_duration_min', '0')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Сб' }))
    page.save()
    await screen.findByText('Настройки сохранены')
    expect(page.writes[0]).toEqual({
      wake_time: '06:45:00',
      lunch_duration_min: 0,
      work_days: [1, 2, 3, 4, 5, 6],
    })
    expect(
      page.client.getQueryState(['schedule', generation, 'calendar-day', '2026-12-04'])
        ?.isInvalidated,
    ).toBe(true)
  })
  it('blocks invalid cross-field values before sending', async () => {
    const page = setup()
    await screen.findByDisplayValue('Анна')
    page.change('work_end', '07:00')
    page.save()
    expect(screen.getByText('Конец работы должен быть позже начала.')).toBeVisible()
    expect(page.writes).toHaveLength(0)
    page.change('work_end', '17:00')
    page.save()
    await screen.findByText('Настройки сохранены')
    expect(page.writes[0]).toEqual({ work_end: '17:00:00' })
  })
  it('preserves edits on conflict and permits retry', async () => {
    const page = setup()
    await screen.findByDisplayValue('Анна')
    page.state.failWrite = 409
    page.change('work_end', '17:00')
    page.save()
    await screen.findByText(/Новый режим несовместим/)
    expect(page.field('work_end')).toHaveValue('17:00')
    expect(useSessionStore.getState().user?.workEnd).toBe('18:00')
    page.state.failWrite = 0
    fireEvent.click(screen.getByRole('button', { name: 'Повторить сохранение' }))
    await screen.findByText('Настройки сохранены')
    expect(useSessionStore.getState().user?.workEnd).toBe('17:00')
  })
  it('keeps new input while an earlier save is in flight', async () => {
    const page = setup()
    await screen.findByDisplayValue('Анна')
    page.state.deferred = true
    page.change('display_name', 'Первое имя')
    page.save()
    await waitFor(() => expect(page.writes).toHaveLength(1))
    page.change('display_name', 'Последнее имя')
    page.state.deferred = false
    await act(async () => page.state.release())
    await screen.findByText('Настройки сохранены')
    expect(page.field('display_name')).toHaveValue('Последнее имя')
    page.save()
    await waitFor(() => expect(useSessionStore.getState().user?.name).toBe('Последнее имя'))
    expect(page.writes).toEqual([{ display_name: 'Первое имя' }, { display_name: 'Последнее имя' }])
  })
  it('cancels a save on session change without applying another account’s response', async () => {
    const page = setup()
    await screen.findByDisplayValue('Анна')
    page.state.deferred = true
    page.change('display_name', 'Изменение')
    page.save()
    await waitFor(() => expect(page.writes).toHaveLength(1))
    act(() => useSessionStore.getState().signOut())
    expect(page.state.signal?.aborted).toBe(true)
    await act(async () => page.state.release())
    expect(useSessionStore.getState().user).toBeNull()
    expect(screen.queryByText('Настройки сохранены')).not.toBeInTheDocument()
  })
  it('shows a real load error and retries instead of saving a local profile', async () => {
    const page = setup()
    await screen.findByDisplayValue('Анна')
    page.state.failRead = true
    await act(async () => {
      await page.client.invalidateQueries({ queryKey: ['settings'] })
    })
    await screen.findByRole('button', { name: 'Повторить загрузку' })
    expect(page.writes).toHaveLength(0)
    expect(localStorage.getItem(`pd-local-profile:${settingsFixture().id}`)).toBeNull()
    page.state.failRead = false
    fireEvent.click(screen.getByRole('button', { name: 'Повторить загрузку' }))
    await screen.findByDisplayValue('Анна')
  })
})
