import { useState } from 'react'
import { useNavigate } from 'react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { paths } from '@/app/router/paths'
import {
  getCalendarConnections,
  getProviderCalendars,
  importCalendarDay,
  type CalendarProvider,
} from '@/shared/api/calendarIntegrations'
import { apiError } from '@/shared/api/errors'
import { scheduleKeys } from '@/shared/api/planningKeys'
import { Button } from '@/shared/ui/button/Button'
import { FormMessage, SelectField } from '@/shared/ui/form-field/FormField'
import { ActionConfirmation } from './ActionConfirmation'
import { taskSessionRequest } from './taskSessionRequest'
import styles from './ActionConfirmation.module.css'

type Props = { date: string; generation: number; onClose: () => void }

const providerNames = { google: 'Google Календарь', yandex: 'Яндекс Календарь' }

export function CalendarImportDialog({ date, generation, onClose }: Props) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const [chosen, setChosen] = useState<CalendarProvider>()
  const [selection, setSelection] = useState<string[]>([])
  const connections = useQuery({
    queryKey: ['calendar-integrations', generation],
    queryFn: ({ signal }) => taskSessionRequest(generation, getCalendarConnections, signal),
    retry: false,
    refetchOnWindowFocus: false,
  })
  const providers = connections.data?.filter((item) => item.status === 'connected') ?? []
  const provider = chosen ?? providers[0]?.provider
  const calendars = useQuery({
    queryKey: ['provider-calendars', generation, provider],
    enabled: !!provider && !connections.isFetching && !connections.isError,
    queryFn: ({ signal }) =>
      taskSessionRequest(generation, (s) => getProviderCalendars(provider!, s), signal),
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
  })
  const onlyCalendar = calendars.data?.length === 1 ? calendars.data[0] : undefined
  const selectedIds = onlyCalendar ? [onlyCalendar.id] : selection
  const action = useMutation({
    mutationFn: () =>
      taskSessionRequest(generation, (signal) =>
        importCalendarDay(provider!, selectedIds, date, signal),
      ),
    retry: false,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: scheduleKeys.all(generation) })
    },
  })
  const busy = action.isPending
  const result = action.data
  const failed = connections.isError ? connections : calendars.isError ? calendars : null
  const settings = (
    <Button
      variant="secondary"
      disabled={busy}
      onClick={() => navigate(paths.settings + '#settings-integrations')}
    >
      Настроить календари
    </Button>
  )
  return (
    <ActionConfirmation title="Импорт из календаря" onClose={onClose} busy={busy}>
      {result ? (
        <div role="status">
          <p>
            {result.events_upserted
              ? 'Добавлено или обновлено событий за сегодня — ' + result.events_upserted
              : 'На сегодня событий нет.'}
          </p>
          {result.events_removed > 0 && <p>Удалено устаревших событий — {result.events_removed}</p>}
        </div>
      ) : (
        <div className={styles.stack}>
          {connections.isPending || connections.isFetching ? (
            <p role="status">Проверяем подключения…</p>
          ) : failed ? (
            <>
              <FormMessage>{apiError(failed.error)}</FormMessage>
              <Button variant="secondary" onClick={() => void failed.refetch()}>
                Повторить
              </Button>
              {settings}
            </>
          ) : !provider ? (
            <>
              <p>Для импорта подключите Яндекс Календарь или Google Календарь в настройках.</p>
              {settings}
            </>
          ) : (
            <>
              {providers.length === 1 ? (
                <p>{providerNames[provider]}</p>
              ) : (
                <SelectField
                  label="Сервис"
                  value={provider}
                  disabled={busy}
                  onChange={(event) => {
                    setChosen(event.target.value as CalendarProvider)
                    setSelection([])
                    action.reset()
                  }}
                >
                  {providers.map((item) => (
                    <option key={item.provider} value={item.provider}>
                      {providerNames[item.provider]}
                    </option>
                  ))}
                </SelectField>
              )}
              {calendars.isPending ? (
                <p role="status">Загружаем календари…</p>
              ) : !calendars.data?.length ? (
                <>
                  <p>Доступных календарей нет.</p>
                  {settings}
                </>
              ) : (
                <>
                  {onlyCalendar ? (
                    <p className={styles.secondary}>{onlyCalendar.name || 'Без названия'}</p>
                  ) : (
                    calendars.data.map((item) => {
                      const checked = selection.includes(item.id)
                      return (
                        <label key={item.id} className={styles.calendarChoice}>
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={busy || (!checked && selection.length >= 10)}
                            onChange={() => {
                              action.reset()
                              setSelection(
                                checked
                                  ? selection.filter((id) => id !== item.id)
                                  : [...selection, item.id],
                              )
                            }}
                          />
                          {item.name || 'Без названия'}
                        </label>
                      )
                    })
                  )}
                  {action.isError && (
                    <>
                      <FormMessage>{apiError(action.error)}</FormMessage>
                      {settings}
                    </>
                  )}
                  <Button disabled={busy || !selectedIds.length} onClick={() => action.mutate()}>
                    {busy ? 'Импортируем…' : 'Импортировать'}
                  </Button>
                </>
              )}
            </>
          )}
        </div>
      )}
      <div className={styles.actions}>
        <Button data-confirm-cancel variant="ghost" disabled={busy} onClick={onClose}>
          {result ? 'Готово' : 'Отмена'}
        </Button>
      </div>
    </ActionConfirmation>
  )
}
