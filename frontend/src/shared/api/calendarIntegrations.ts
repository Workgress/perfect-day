import { http } from './http'

export type CalendarProvider = 'google' | 'yandex'
export type CalendarConnection = {
  provider: CalendarProvider
  status: 'not_configured' | 'disconnected' | 'connected' | 'needs_reconnect'
}

const root = '/calendar-integrations'

export function getProviderCalendars(provider: CalendarProvider, signal: AbortSignal) {
  return http<{ id: string; name: string }[]>(root + '/' + provider + '/calendars', {
    signal,
    cache: 'no-store',
  })
}

export type CalendarImportResult = {
  imported_at: string
  events_upserted: number
  events_removed: number
}

export function importCalendarEvents(
  provider: CalendarProvider,
  ids: string[],
  from: string,
  to: string,
  signal: AbortSignal,
) {
  return http<CalendarImportResult>(root + '/' + provider + '/import', {
    method: 'POST',
    body: { calendar_ids: ids, from, to },
    signal,
  })
}

export function getCalendarConnections(signal: AbortSignal) {
  return http<CalendarConnection[]>(root, { signal, cache: 'no-store' })
}

export async function startGoogleCalendar(signal: AbortSignal) {
  const { authorization_url } = await http<{ authorization_url: string }>(
    root + '/google/oauth/start',
    { method: 'POST', signal },
  )
  const url = new URL(authorization_url)
  if (url.origin !== 'https://accounts.google.com')
    throw new Error('Не удалось получить ссылку для подключения Google Календаря.')
  return url.href
}

export function completeGoogleCalendar(code: string, signal: AbortSignal) {
  if (!code || code.length > 256)
    throw new Error('Ссылка недействительна. Подключите Google Календарь заново.')
  return http<CalendarConnection>(root + '/google/oauth/complete', {
    method: 'POST',
    body: { code },
    signal,
  })
}

export function connectYandexCalendar(login: string, password: string, signal: AbortSignal) {
  return http<CalendarConnection>(root + '/yandex/connect', {
    method: 'POST',
    body: { login, app_password: password },
    signal,
  })
}

export function disconnectCalendar(provider: CalendarProvider, signal: AbortSignal) {
  return http<void>(root + '/' + provider, { method: 'DELETE', signal })
}
