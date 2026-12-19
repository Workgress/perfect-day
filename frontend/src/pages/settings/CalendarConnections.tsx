import { useEffect, useEffectEvent, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { taskSessionRequest } from '@/pages/today/taskSessionRequest'
import { CalendarImportDialog } from '@/pages/today/CalendarImportDialog'
import { localDate } from '@/shared/lib/dateTime'
import {
  calendarNames,
  formatImportTime,
  readLastImport,
  saveLastImport,
} from '@/shared/model/calendarImport'
import { useSessionStore } from '@/stores/session'
import {
  completeGoogleCalendar,
  connectYandexCalendar,
  disconnectCalendar,
  getCalendarConnections,
  startGoogleCalendar,
  type CalendarProvider,
  type CalendarConnection,
} from '@/shared/api/calendarIntegrations'
import { apiError } from '@/shared/api/errors'
import { scheduleKeys } from '@/shared/api/planningKeys'
import { Button } from '@/shared/ui/button/Button'
import { FormMessage } from '@/shared/ui/form-field/FormField'
import { CalendarConnectionDialog } from './CalendarConnectionDialog'
import { SettingsAsset } from './SettingsAsset'
import styles from './SettingsPage.module.css'

const statuses = {
  connected: 'Подключён',
  disconnected: 'Не подключён',
  needs_reconnect: 'Требуется повторное подключение',
  not_configured: 'Сервис не настроен',
}

type Dialog =
  | { kind: 'connect' | 'disconnect'; provider: CalendarProvider }
  | { kind: 'import'; provider: CalendarProvider; date: string }

export function CalendarConnections({
  generation,
  unsaved,
}: {
  generation: number
  unsaved: boolean
}) {
  const client = useQueryClient()
  const userId = useSessionStore((state) => state.user?.id)
  const timezone = useSessionStore((state) => state.timezone)
  const [dialog, setDialog] = useState<Dialog | null>(null)
  const [busy, setBusy] = useState<CalendarProvider | null>(null)
  const [error, setError] = useState('')
  const connections = useQuery({
    queryKey: ['calendar-integrations', generation],
    queryFn: ({ signal }) => taskSessionRequest(generation, getCalendarConnections, signal),
    refetchOnWindowFocus: 'always',
    retry: false,
  })

  async function run(
    provider: CalendarProvider,
    request: (signal: AbortSignal) => Promise<CalendarConnection | void | string>,
  ) {
    if (busy) return
    setBusy(provider)
    setError('')
    try {
      const result = await taskSessionRequest(generation, request)
      if (typeof result === 'string') {
        window.location.assign(result)
        return
      }
      if (result === undefined) {
        saveLastImport(userId, provider, null)
        client.removeQueries({ queryKey: ['calendar-selection', generation, provider] })
      }
      setDialog(null)
      void client.invalidateQueries({ queryKey: scheduleKeys.all(generation) })
      await client.cancelQueries({ queryKey: ['calendar-integrations', generation] })
      await connections.refetch()
    } catch (reason) {
      setError(apiError(reason))
    } finally {
      setBusy(null)
    }
  }

  const finishGoogle = useEffectEvent((code: string) => {
    void run('google', (signal) => completeGoogleCalendar(code, signal))
  })

  useEffect(() => {
    const params = new URLSearchParams(window.location.hash.slice(1))
    const code = params.get('calendar_google_code')
    if (code === null) return
    window.history.replaceState(
      window.history.state,
      '',
      window.location.pathname + window.location.search + '#settings-integrations',
    )
    document.getElementById('settings-integrations')?.scrollIntoView?.()
    queueMicrotask(() => finishGoogle(code))
  }, [])

  function open(next: Dialog) {
    setError('')
    setDialog(next)
  }

  function connect(provider: CalendarProvider) {
    if (provider === 'yandex') open({ kind: 'connect', provider })
    else if (unsaved) setError('Сохраните изменения в настройках перед переходом в Google.')
    else void run(provider, startGoogleCalendar)
  }

  return (
    <div className={styles.calendarConnections}>
      {connections.isError ? (
        <div>
          <FormMessage>{apiError(connections.error)}</FormMessage>
          <Button
            size="s"
            variant="secondary"
            disabled={connections.isFetching}
            onClick={() => void connections.refetch()}
          >
            Повторить
          </Button>
        </div>
      ) : !connections.data ? (
        <p role="status">Загружаем календари…</p>
      ) : (
        connections.data.map(({ provider, status }) => {
          const name = calendarNames[provider]
          const lastImport = status === 'connected' && readLastImport(userId, provider)
          const reconnect = status === 'needs_reconnect'
          const label = reconnect ? 'Переподключить' : 'Подключить'
          return (
            <div key={provider} className={styles.calendarConnection}>
              <div className={styles.calendarIcon}>
                <SettingsAsset name="calendar-provider" className={styles.providerAsset} />
              </div>
              <div className={styles.calendarText}>
                <p>{name}</p>
                <p role="status" data-status={status}>
                  {busy === provider
                    ? dialog?.kind === 'disconnect'
                      ? 'Отключаем…'
                      : 'Подключаем…'
                    : statuses[status]}
                  {lastImport && !busy && (
                    <span>
                      {' '}
                      · Импорт в этом браузере{' '}
                      <time dateTime={lastImport}>{formatImportTime(lastImport, timezone)}</time>
                    </span>
                  )}
                </p>
              </div>
              <div className={styles.calendarConnect}>
                {status === 'connected' && (
                  <Button
                    variant="secondary"
                    size="s"
                    disabled={!!busy}
                    aria-label={'Импортировать события · ' + name}
                    onClick={() =>
                      open({ kind: 'import', provider, date: localDate(new Date(), timezone) })
                    }
                  >
                    Импортировать
                  </Button>
                )}
                {status !== 'connected' && (
                  <Button
                    variant="secondary"
                    size="s"
                    disabled={!!busy || status === 'not_configured'}
                    aria-label={label + ' ' + name}
                    onClick={() => connect(provider)}
                  >
                    {label}
                  </Button>
                )}
                {(status === 'connected' || reconnect) && (
                  <Button
                    variant={reconnect ? 'ghost' : 'secondary'}
                    size="s"
                    disabled={!!busy}
                    aria-label={'Отключить ' + name}
                    onClick={() => open({ kind: 'disconnect', provider })}
                  >
                    Отключить
                  </Button>
                )}
              </div>
            </div>
          )
        })
      )}
      {!dialog && error && <FormMessage>{error}</FormMessage>}
      {dialog?.kind === 'import' ? (
        <CalendarImportDialog
          source={dialog.provider}
          date={dialog.date}
          generation={generation}
          onClose={() => setDialog(null)}
        />
      ) : (
        dialog && (
          <CalendarConnectionDialog
            name={calendarNames[dialog.provider]}
            disconnect={dialog.kind === 'disconnect'}
            busy={!!busy}
            error={error}
            onClose={() => {
              setDialog(null)
              setError('')
            }}
            onSubmit={(login, password) => {
              if (dialog.kind === 'disconnect')
                void run(dialog.provider, (signal) => disconnectCalendar(dialog.provider, signal))
              else void run('yandex', (signal) => connectYandexCalendar(login, password, signal))
            }}
          />
        )
      )}
    </div>
  )
}
