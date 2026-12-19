import { useState } from 'react'
import { useSessionStore } from '@/stores/session'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { calendarNames, formatImportTime, saveLastImport } from '@/shared/model/calendarImport'
import { isCalendarDate } from '@/shared/lib/dateTime'
import {
  getCalendarConnections,
  getProviderCalendars,
  importCalendarEvents,
  type CalendarProvider,
} from '@/shared/api/calendarIntegrations'
import { apiError, apiProblem } from '@/shared/api/errors'
import { scheduleKeys } from '@/shared/api/planningKeys'
import { Button } from '@/shared/ui/button/Button'
import { FormMessage, SelectField, TextField } from '@/shared/ui/form-field/FormField'
import { ActionConfirmation } from './ActionConfirmation'
import { taskSessionRequest } from './taskSessionRequest'
import styles from './ActionConfirmation.module.css'

type Props = {
  date: string
  generation: number
  onClose: () => void
  source?: CalendarProvider
  onSettings?: () => void
}

export function CalendarImportDialog({ date, generation, onClose, source, onSettings }: Props) {
  const userId = useSessionStore((state) => state.user?.id)
  const timezone = useSessionStore((state) => state.timezone)
  const client = useQueryClient()
  const [chosen, setChosen] = useState<CalendarProvider>()
  const [selection, setSelection] = useState<string[]>()
  const [from, setFrom] = useState(date)
  const [to, setTo] = useState(date)
  const today = from === date && to === date
  const periodError =
    !isCalendarDate(from) || !isCalendarDate(to) || from < '0001-01-01'
      ? 'Укажите обе даты.'
      : from > to
        ? 'Дата окончания раньше даты начала.'
        : Date.parse(to) - Date.parse(from) >= 42 * 86400000
          ? 'Выберите период не длиннее 42 дней.'
          : ''
  const connections = useQuery({
    queryKey: ['calendar-integrations', generation],
    queryFn: ({ signal }) => taskSessionRequest(generation, getCalendarConnections, signal),
    retry: false,
    refetchOnWindowFocus: false,
  })
  const providers =
    connections.data?.filter(
      (item) => item.status === 'connected' && (!source || item.provider === source),
    ) ?? []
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
  const selectionKey = ['calendar-selection', generation, provider]
  const remembered = selection ?? client.getQueryData<string[]>(selectionKey) ?? []
  const selectedIds = onlyCalendar
    ? [onlyCalendar.id]
    : remembered.filter((id) => calendars.data?.some((item) => item.id === id))
  const action = useMutation({
    mutationFn: () =>
      taskSessionRequest(generation, (signal) =>
        importCalendarEvents(provider!, selectedIds, from, to, signal),
      ),
    retry: false,
    onSuccess: (result) => {
      saveLastImport(userId, provider!, result.imported_at)
      client.setQueryData(selectionKey, selectedIds)
      void client.invalidateQueries({ queryKey: scheduleKeys.all(generation) })
    },
    onError: (error) => {
      if (apiProblem(error)?.code === 'CALENDAR_RECONNECT_REQUIRED') void connections.refetch()
    },
  })
  const busy = action.isPending
  const result = action.data
  const failed = connections.isError ? connections : calendars.isError ? calendars : null
  const settings = onSettings && (
    <Button variant="secondary" disabled={busy} onClick={onSettings}>
      Настроить календари
    </Button>
  )
  return (
    <ActionConfirmation title="Импорт из календаря" onClose={onClose} busy={busy}>
      {result ? (
        <div role="status">
          <p>
            {result.events_upserted
              ? 'Добавлено или обновлено событий ' +
                (today ? 'за сегодня' : 'за выбранный период') +
                ' — ' +
                result.events_upserted
              : today
                ? 'На сегодня событий нет.'
                : 'За выбранный период событий нет.'}
          </p>
          {result.events_removed > 0 && <p>Удалено устаревших событий — {result.events_removed}</p>}
          {result.imported_at && (
            <p className={styles.secondary}>
              Импорт завершён · {formatImportTime(result.imported_at, timezone)}
            </p>
          )}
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
              <p>
                {source
                  ? 'Подключите календарь заново в настройках.'
                  : 'Для импорта подключите Яндекс Календарь или Google Календарь в настройках.'}
              </p>
              {settings}
            </>
          ) : (
            <>
              {providers.length === 1 ? (
                <p>{calendarNames[provider]}</p>
              ) : (
                <SelectField
                  label="Сервис"
                  value={provider}
                  disabled={busy}
                  onChange={(event) => {
                    setChosen(event.target.value as CalendarProvider)
                    setSelection(undefined)
                    action.reset()
                  }}
                >
                  {providers.map((item) => (
                    <option key={item.provider} value={item.provider}>
                      {calendarNames[item.provider]}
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
                      const checked = selectedIds.includes(item.id)
                      return (
                        <label key={item.id} className={styles.calendarChoice}>
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={busy || (!checked && selectedIds.length >= 10)}
                            onChange={() => {
                              action.reset()
                              setSelection(
                                checked
                                  ? selectedIds.filter((id) => id !== item.id)
                                  : [...selectedIds, item.id],
                              )
                            }}
                          />
                          {item.name || 'Без названия'}
                        </label>
                      )
                    })
                  )}
                  <div className={styles.importRange}>
                    <TextField
                      type="date"
                      label="С даты"
                      value={from}
                      disabled={busy}
                      onChange={(event) => {
                        const next = event.target.value
                        if (next && (to === from || next > to)) setTo(next)
                        setFrom(next)
                        action.reset()
                      }}
                    />
                    <TextField
                      type="date"
                      label="По дату включительно"
                      value={to}
                      min={from}
                      disabled={busy}
                      onChange={(event) => {
                        setTo(event.target.value)
                        action.reset()
                      }}
                    />
                  </div>
                  {periodError && <FormMessage>{periodError}</FormMessage>}
                  {action.isError && (
                    <>
                      <FormMessage>{apiError(action.error)}</FormMessage>
                      {settings}
                    </>
                  )}
                  <Button
                    disabled={busy || !selectedIds.length || !!periodError}
                    onClick={() => action.mutate()}
                  >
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
