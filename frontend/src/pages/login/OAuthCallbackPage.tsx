import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { paths } from '@/app/router/paths'
import { announceLogin } from '@/app/session'
import { OnboardingShell } from '@/shared/ui/onboarding/OnboardingShell'
import { FormMessage } from '@/shared/ui/form-field/FormField'
import { useSessionStore } from '@/stores/session'
import { normalizeAuthError } from './auth'
import { completeOAuthLogin, completeOAuthLink, loginProviders, providerNames } from './oauth'

export function OAuthCallbackPage() {
  const navigate = useNavigate()
  const [params] = useState(() => new URLSearchParams(window.location.hash.slice(1)))
  const provider = loginProviders.find((key) => key === params.get('provider'))
  const linking = params.get('purpose') === 'link'
  const code = params.get('code')
  const valid = !!provider && !!code && (linking || !params.has('purpose'))
  const [message, setMessage] = useState(() =>
    !valid ? 'Ссылка входа недействительна. Начните вход заново.' : '',
  )
  const operation = useRef<ReturnType<typeof completeOAuthLogin> | Promise<void> | null>(null)
  useEffect(() => {
    window.history.replaceState(window.history.state, '', window.location.pathname)
    if (!valid) {
      return
    }
    let active = true
    // Reuse the one-time exchange during React StrictMode effect replay.
    operation.current ??= linking
      ? completeOAuthLink(provider, code)
      : completeOAuthLogin(provider, code)
    void operation.current
      .then((result) => {
        if (!active) return
        if (!result) {
          navigate(paths.settings + '#settings-login', { replace: true })
          return
        }
        useSessionStore
          .getState()
          .signIn({ accessToken: result.access_token, expiresIn: result.expires_in })
        announceLogin()
        navigate(paths.today, { replace: true })
      })
      .catch((error: unknown) => {
        if (active) setMessage(normalizeAuthError(error).message)
      })
    return () => {
      active = false
    }
  }, [navigate, valid, provider, code, linking])
  return (
    <OnboardingShell step={1}>
      <h1 className="text-heading">
        {linking ? 'Подключение' : 'Вход через'} {provider ? providerNames[provider] : 'сервис'}
      </h1>
      {message ? (
        <>
          <FormMessage>{message}</FormMessage>
          <Link to={linking ? paths.settings : paths.login}>
            {linking ? 'Вернуться к настройкам' : 'Вернуться ко входу'}
          </Link>
        </>
      ) : (
        <p role="status">{linking ? 'Подключаем аккаунт…' : 'Завершаем вход…'}</p>
      )}
    </OnboardingShell>
  )
}
