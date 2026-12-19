import { StrictMode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react'
import { useSessionStore } from '@/stores/session'
import { CalendarConnections } from './CalendarConnections'

function setup(google = 'not_configured') {
  let yandex = 'disconnected'
  const fetchMock = vi.fn<typeof fetch>(async (url, init) => {
    const path = new URL(String(url)).pathname
    if (path.endsWith('/calendar-integrations'))
      return Response.json([
        { provider: 'google', status: google },
        { provider: 'yandex', status: yandex },
      ])
    if (path.endsWith('/yandex/connect')) {
      yandex = 'connected'
      return Response.json({ provider: 'yandex', status: yandex })
    }
    if (path.endsWith('/yandex') && init?.method === 'DELETE') {
      yandex = 'disconnected'
      return new Response(null, { status: 204 })
    }
    if (path.endsWith('/google/oauth/complete')) {
      google = 'connected'
      return Response.json({ provider: 'google', status: google })
    }
    throw new Error('Unexpected request')
  })
  vi.stubGlobal('fetch', fetchMock)
  useSessionStore.getState().signIn({ accessToken: 'test' })
  render(
    <StrictMode>
      <QueryClientProvider client={new QueryClient()}>
        <CalendarConnections generation={useSessionStore.getState().generation} unsaved={false} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return fetchMock
}

it('connects Yandex with an app password and confirms before removing imported events', async () => {
  const request = setup()
  fireEvent.click(await screen.findByRole('button', { name: 'Подключить Яндекс Календарь' }))
  expect(screen.getByRole('button', { name: 'Подключить Google Календарь' })).toBeDisabled()
  expect(screen.queryByText(/iCloud/)).toBeNull()
  const modal = within(screen.getByRole('dialog'))
  fireEvent.change(modal.getByLabelText('Логин Яндекса'), { target: { value: 'user' } })
  const password = modal.getByLabelText('Пароль приложения')
  expect(password).toHaveAttribute('type', 'password')
  fireEvent.change(password, { target: { value: 'test-secret' } })
  fireEvent.click(modal.getByRole('button', { name: 'Подключить' }))
  const remove = await screen.findByRole('button', { name: 'Отключить Яндекс Календарь' })
  expect(request).toHaveBeenCalledWith(
    expect.anything(),
    expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ login: 'user', app_password: 'test-secret' }),
    }),
  )
  fireEvent.click(remove)
  expect(screen.getByText(/Импортированные события удалятся/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Отмена' }))
  expect(remove).toBeEnabled()
  fireEvent.click(remove)
  fireEvent.click(screen.getByRole('button', { name: 'Отключить' }))
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Подключить Яндекс Календарь' })).toBeEnabled(),
  )
})

it('completes Google once and removes the ticket from the URL', async () => {
  window.history.replaceState(null, '', '/settings#calendar_google_code=ticket')
  try {
    const request = setup('disconnected')
    await screen.findByRole('button', { name: 'Отключить Google Календарь' })
    expect(window.location.hash).toBe('#settings-integrations')
    const calls = request.mock.calls.filter(([url]) =>
      String(url).endsWith('/google/oauth/complete'),
    )
    expect(calls).toHaveLength(1)
    expect(calls[0][1]?.body).toBe(JSON.stringify({ code: 'ticket' }))
  } finally {
    window.history.replaceState(null, '', '/')
  }
})

it('offers reconnect and disconnect if access has expired', async () => {
  setup('needs_reconnect')
  expect(
    await screen.findByRole('button', { name: 'Переподключить Google Календарь' }),
  ).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Отключить Google Календарь' })).toBeEnabled()
})
