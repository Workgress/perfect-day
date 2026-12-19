import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { paths } from '@/app/router/paths'
import { announceLogin } from '@/app/session'
import { OnboardingShell } from '@/shared/ui/onboarding/OnboardingShell'
import { FormMessage } from '@/shared/ui/form-field/FormField'
import { useSessionStore } from '@/stores/session'
import { normalizeAuthError } from './auth'
import { completeYandexLogin } from './oauth'

export function OAuthCallbackPage() {
  const navigate = useNavigate()
  const [params] = useState(() => new URLSearchParams(window.location.hash.slice(1)))
  const [message, setMessage] = useState(() =>
    !params.get('code') || params.get('provider') !== 'yandex' || params.has('purpose')
      ? 'Ссылка входа недействительна. Начните вход заново.'
      : '',
  )
  const operation = useRef<ReturnType<typeof completeYandexLogin> | null>(null)
  useEffect(() => {
    window.history.replaceState(window.history.state, '', window.location.pathname)
    const code = params.get('code')
    if (!code || params.get('provider') !== 'yandex' || params.has('purpose')) {
      return
    }
    let active = true
    // Reuse the one-time exchange during React StrictMode effect replay.
    operation.current ??= completeYandexLogin(code)
    void operation.current
      .then((result) => {
        if (!active) return
        if ('message' in result) {
          setMessage(result.message)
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
  }, [navigate, params])
  return (
    <OnboardingShell step={1}>
      <h1 className="text-heading">Вход через Яндекс ID</h1>
      {message ? (
        <>
          <FormMessage>{message}</FormMessage>
          <Link to={paths.login}>Вернуться ко входу</Link>
        </>
      ) : (
        <p role="status">Завершаем вход…</p>
      )}
    </OnboardingShell>
  )
}
