import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { paths } from '@/app/router/paths'
import { announceLogin } from '@/app/session'
import { OnboardingShell } from '@/shared/ui/onboarding/OnboardingShell'
import { FormMessage } from '@/shared/ui/form-field/FormField'
import { useSessionStore } from '@/stores/session'
import { normalizeAuthError } from './auth'
import { completeOAuthLogin } from './oauth'

export function OAuthCallbackPage() {
  const navigate = useNavigate()
  const [params] = useState(() => new URLSearchParams(window.location.hash.slice(1)))
  const provider = params.get('provider')
  const code = params.get('code')
  const valid = (provider === 'yandex' || provider === 'vk') && !!code && !params.has('purpose')
  const [message, setMessage] = useState(() =>
    !valid ? 'Ссылка входа недействительна. Начните вход заново.' : '',
  )
  const operation = useRef<ReturnType<typeof completeOAuthLogin> | null>(null)
  useEffect(() => {
    window.history.replaceState(window.history.state, '', window.location.pathname)
    if (!valid) {
      return
    }
    let active = true
    // Reuse the one-time exchange during React StrictMode effect replay.
    operation.current ??= completeOAuthLogin(provider, code)
    void operation.current
      .then((result) => {
        if (!active) return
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
  }, [navigate, valid, provider, code])
  return (
    <OnboardingShell step={1}>
      <h1 className="text-heading">
        {provider === 'vk' ? 'Вход через VK ID' : 'Вход через Яндекс ID'}
      </h1>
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
