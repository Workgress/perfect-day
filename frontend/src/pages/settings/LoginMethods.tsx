import { useEffect, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import {
  loginProviders,
  providerNames,
  startOAuthLogin,
  type LoginProvider,
} from '@/pages/login/oauth'
import { requestPasswordRecovery } from '@/pages/login/auth'
import { http } from '@/shared/api/http'
import { apiError } from '@/shared/api/errors'
import { Button } from '@/shared/ui/button/Button'
import { FormMessage, TextField } from '@/shared/ui/form-field/FormField'
import { useSessionStore } from '@/stores/session'
import styles from './SettingsPage.module.css'

type Methods = {
  email: string | null
  email_verified: boolean
  has_password: boolean
  providers: LoginProvider[]
  available: LoginProvider[]
}

type Action =
  | { kind: 'link' | 'unlink'; provider: LoginProvider }
  | { kind: 'email' | 'password'; email: string }

export function LoginMethods({ generation, unsaved }: { generation: number; unsaved: boolean }) {
  const [address, setAddress] = useState<string | null>(null)
  const [removing, setRemoving] = useState<LoginProvider | null>(null)
  const methods = useQuery({
    queryKey: ['login-methods', generation],
    queryFn: ({ signal }) => http<Methods>('/auth/methods', { signal, cache: 'no-store' }),
    retry: false,
    refetchOnWindowFocus: 'always',
  })
  useEffect(() => {
    if (methods.isSuccess && window.location.hash === '#settings-login')
      document.getElementById('settings-login')?.scrollIntoView?.()
  }, [methods.isSuccess])
  const action = useMutation({
    retry: false,
    mutationFn: async (item: Action) => {
      const current = () => useSessionStore.getState().generation === generation
      if (!current()) throw new Error('Войдите в аккаунт заново.')
      const controller = new AbortController()
      switch (item.kind) {
        case 'email':
          await http('/auth/email/link', { method: 'POST', body: { email: item.email } })
          return 'Откройте ссылку из письма в этом браузере, чтобы подтвердить адрес.'
        case 'password':
          await requestPasswordRecovery(item.email, controller.signal)
          return 'Проверьте почту. По ссылке из письма можно задать пароль. Затем войдите заново.'
        case 'link': {
          const url = await startOAuthLogin(item.provider, controller.signal, true)
          if (current()) window.location.assign(url)
          return ''
        }
        case 'unlink':
          await http('/auth/methods/' + item.provider, { method: 'DELETE' })
          if (current()) {
            setRemoving(null)
            await methods.refetch()
          }
          return providerNames[item.provider] + ' отключён.'
      }
    },
  })
  const data = methods.data
  const busy = action.isPending
  const passwordLogin = data?.has_password && data.email_verified
  const verified = data?.email_verified ? data.email : null
  return (
    <section id="settings-login" aria-labelledby="login-methods-heading" className={styles.section}>
      <div className={styles.sectionHeading}>
        <h2 id="login-methods-heading">Способы входа</h2>
        {data && !verified && (
          <p>Почту можно добавить позже. Она поможет восстановить доступ к аккаунту.</p>
        )}
      </div>
      {methods.isError ? (
        <div>
          <FormMessage>{apiError(methods.error)}</FormMessage>
          <Button size="s" variant="secondary" onClick={() => void methods.refetch()}>
            Повторить
          </Button>
        </div>
      ) : !data ? (
        <p role="status">Загружаем способы входа…</p>
      ) : (
        <>
          <form
            className={styles.emailLink}
            onSubmit={(event) => {
              event.preventDefault()
              if (!busy && !verified)
                action.mutate({ kind: 'email', email: (address ?? data.email ?? '').trim() })
            }}
          >
            <TextField
              type="email"
              label="Email"
              autoComplete="email"
              required
              readOnly={!!verified}
              disabled={busy}
              value={verified || (address ?? data.email ?? '')}
              placeholder="name@example.com"
              onChange={(event) => {
                setAddress(event.target.value)
                action.reset()
              }}
            />
            {verified ? (
              <span className="text-caption">Подтверждён</span>
            ) : (
              <Button type="submit" variant="secondary" disabled={busy}>
                {data.email ? 'Подтвердить почту' : 'Добавить почту'}
              </Button>
            )}
          </form>
          <div>
            {loginProviders.map((provider) => {
              const linked = data.providers.includes(provider)
              const available = data.available.includes(provider)
              const last =
                linked &&
                !passwordLogin &&
                !data.providers.some(
                  (other) => other !== provider && data.available.includes(other),
                )
              const name = providerNames[provider]
              return (
                <div key={provider} className={styles.toggleRow}>
                  <div className={styles.toggleText}>
                    <p>{name}</p>
                    <p>
                      {removing === provider
                        ? 'Отключить этот способ входа?'
                        : last
                          ? 'Единственный способ входа'
                          : linked
                            ? 'Подключён'
                            : available
                              ? 'Не подключён'
                              : 'Пока недоступен'}
                    </p>
                  </div>
                  {linked &&
                    !last &&
                    (removing === provider ? (
                      <div className={styles.unlinkActions}>
                        <Button
                          size="s"
                          variant="ghost"
                          disabled={busy}
                          onClick={() => setRemoving(null)}
                        >
                          Отмена
                        </Button>
                        <Button
                          size="s"
                          variant="secondary"
                          disabled={busy}
                          onClick={() => action.mutate({ kind: 'unlink', provider })}
                        >
                          Отключить
                        </Button>
                      </div>
                    ) : (
                      <Button
                        aria-label={'Отключить ' + name}
                        size="s"
                        variant="secondary"
                        disabled={busy}
                        onClick={() => {
                          action.reset()
                          setRemoving(provider)
                        }}
                      >
                        Отключить
                      </Button>
                    ))}
                  {!linked && available && (
                    <Button
                      aria-label={'Подключить ' + name}
                      variant="secondary"
                      size="s"
                      disabled={busy || unsaved}
                      onClick={() => action.mutate({ kind: 'link', provider })}
                    >
                      Подключить
                    </Button>
                  )}
                </div>
              )
            })}
            <div className={styles.toggleRow}>
              <div className={styles.toggleText}>
                <p>Пароль</p>
                <p>
                  {passwordLogin
                    ? 'Установлен'
                    : verified
                      ? 'Отправим ссылку на вашу почту'
                      : 'Сначала подтвердите почту'}
                </p>
              </div>
              {verified && (
                <Button
                  size="s"
                  variant="secondary"
                  disabled={busy}
                  onClick={() => action.mutate({ kind: 'password', email: verified })}
                >
                  {passwordLogin ? 'Сменить пароль' : 'Установить пароль'}
                </Button>
              )}
            </div>
          </div>
          {action.isError && <FormMessage>{apiError(action.error)}</FormMessage>}
          {action.data && (
            <p role="status" className="text-body-s">
              {action.data}
            </p>
          )}
        </>
      )}
    </section>
  )
}
