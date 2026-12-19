import { StrictMode } from 'react'
import { screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { renderWithProviders } from '@/test/renderWithProviders'
import { useSessionStore } from '@/stores/session'
import { OAuthCallbackPage } from './OAuthCallbackPage'
import { completeOAuthLogin, completeOAuthLink } from './oauth'

vi.mock('./oauth', async (original) => ({
  ...(await original<typeof import('./oauth')>()),
  completeOAuthLogin: vi.fn(),
  completeOAuthLink: vi.fn(),
}))

function renderCallback(hash = '#code=one-time&provider=yandex') {
  window.history.replaceState(null, '', '/login/oauth/callback' + hash)
  return renderWithProviders(
    <StrictMode>
      <MemoryRouter initialEntries={['/login/oauth/callback']}>
        <Routes>
          <Route path="/login/oauth/callback" element={<OAuthCallbackPage />} />
          <Route path="/settings" element={<h1>Настройки</h1>} />
          <Route path="/today" element={<h1>План</h1>} />
        </Routes>
      </MemoryRouter>
    </StrictMode>,
  )
}

beforeEach(() => {
  vi.mocked(completeOAuthLogin).mockReset()
  useSessionStore.getState().signOut()
})

it.each(['google', 'yandex', 'vk'])(
  'exchanges the %s code once in StrictMode and clears the fragment',
  async (provider) => {
    vi.mocked(completeOAuthLogin).mockResolvedValue({
      access_token: 'access',
      token_type: 'bearer',
      expires_in: 900,
    })
    renderCallback('#code=one-time&provider=' + provider)
    expect(await screen.findByRole('heading', { name: 'План' })).toBeVisible()
    expect(completeOAuthLogin).toHaveBeenCalledExactlyOnceWith(provider, 'one-time')
    expect(useSessionStore.getState().accessToken).toBe('access')
    expect(window.location.hash).toBe('')
  },
)

it('offers a fresh login after an expired exchange without creating a session', async () => {
  vi.mocked(completeOAuthLogin).mockRejectedValue(new Error('Expired'))
  renderCallback()
  expect(await screen.findByRole('link', { name: 'Вернуться ко входу' })).toHaveAttribute(
    'href',
    '/login',
  )
  expect(useSessionStore.getState().accessToken).toBeNull()
})

it('links the provider without replacing the current session', async () => {
  vi.mocked(completeOAuthLink).mockResolvedValue(undefined)
  useSessionStore.getState().signIn({ accessToken: 'existing' })
  renderCallback('#code=one-time&provider=vk&purpose=link')
  expect(await screen.findByRole('heading', { name: 'Настройки' })).toBeVisible()
  expect(completeOAuthLink).toHaveBeenCalledExactlyOnceWith('vk', 'one-time')
  expect(completeOAuthLogin).not.toHaveBeenCalled()
  expect(useSessionStore.getState().accessToken).toBe('existing')
})

it('rejects unknown callback purposes', async () => {
  renderCallback('#code=one-time&provider=yandex&purpose=other')
  await waitFor(() => expect(screen.getByText(/Ссылка входа недействительна/)).toBeVisible())
  expect(completeOAuthLogin).not.toHaveBeenCalled()
})
