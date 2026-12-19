import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, MemoryRouter, RouterProvider } from 'react-router'
import { routes } from '@/app/router/routes'
import { renderWithProviders } from '@/test/renderWithProviders'
import { useSessionStore } from '@/stores/session'
import { VerifyEmailPage } from './VerifyEmailPage'
import { installApiServer } from '@/test/apiServer'

describe('email verification', () => {
  afterEach(() => window.history.replaceState(null, '', '/'))

  it('restores the original account before confirming an address in a new tab', async () => {
    window.history.replaceState(null, '', '/verify-email#token=link.ticket')
    const request = vi.fn<typeof fetch>(async (url, init) => {
      if (String(url).endsWith('/auth/refresh'))
        return Response.json({ access_token: 'existing', token_type: 'bearer', expires_in: 900 })
      expect(String(url)).toMatch(/\/auth\/email\/confirm$/)
      expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer existing')
      expect(JSON.parse(String(init?.body))).toEqual({ token: 'link.ticket' })
      return new Response(null, { status: 204 })
    })
    vi.stubGlobal('fetch', request)
    const router = createMemoryRouter(
      [
        { path: '/verify-email', element: <VerifyEmailPage /> },
        { path: '/settings', element: <h1>Настройки</h1> },
      ],
      { initialEntries: ['/verify-email'] },
    )
    renderWithProviders(<RouterProvider router={router} />)
    expect(request).not.toHaveBeenCalled()
    await userEvent.click(await screen.findByRole('button', { name: 'Подтвердить почту' }))
    expect(await screen.findByRole('heading', { name: 'Настройки' })).toBeVisible()
    expect(request).toHaveBeenCalledTimes(2)
    expect(router.state.location.hash).toBe('#settings-login')
  })

  it('keeps the success screen visible and loads onboarding only after continuing', async () => {
    window.history.replaceState(null, '', '/verify-email#token=confirmation-flow')
    const fetchMock = installApiServer()
    const router = createMemoryRouter(routes, { initialEntries: ['/verify-email'] })
    renderWithProviders(<RouterProvider router={router} />)
    await userEvent.click(await screen.findByRole('button', { name: 'Подтвердить почту' }))
    expect(await screen.findByRole('heading', { name: 'Почта подтверждена' })).toHaveFocus()
    expect(router.state.location.pathname).toBe('/verify-email')
    expect(fetchMock).toHaveBeenCalledTimes(1)
    await userEvent.click(screen.getByRole('button', { name: 'Продолжить настройку' }))
    expect(await screen.findByRole('heading', { name: 'Когда вы родились?' })).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/onboarding/birth-date')
  })
  it('clears the fragment without consuming the token until explicit confirmation', async () => {
    window.history.replaceState(null, '', '/verify-email#token=one-time-token')
    const fetchMock = installApiServer()
    renderWithProviders(
      <MemoryRouter>
        <VerifyEmailPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(window.location.hash).toBe(''))
    expect(fetchMock).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Подтвердить почту' }))
    await waitFor(() => expect(useSessionStore.getState().accessToken).toBe('real-test-token'))
    expect(screen.getByRole('heading', { name: 'Почта подтверждена' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Продолжить настройку' })).toBeEnabled()
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
      token: 'one-time-token',
    })
    expect(localStorage.getItem('pd-session')).not.toContain('one-time-token')
    window.history.replaceState(null, '', '/')
  })
})
