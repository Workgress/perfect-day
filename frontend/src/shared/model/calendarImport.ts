import type { CalendarProvider } from '@/shared/api/calendarIntegrations'

export const calendarNames = { google: 'Google Календарь', yandex: 'Яндекс Календарь' }

function lastImportKey(userId: string, provider: CalendarProvider) {
  return 'pd-calendar-import:' + userId + ':' + provider
}

export function readLastImport(userId: string | undefined, provider: CalendarProvider) {
  if (!userId) return null
  try {
    const saved = localStorage.getItem(lastImportKey(userId, provider))
    return saved && Number.isFinite(Date.parse(saved)) ? saved : null
  } catch {
    return null
  }
}

export function saveLastImport(
  userId: string | undefined,
  provider: CalendarProvider,
  at: string | null,
) {
  if (!userId) return
  try {
    const key = lastImportKey(userId, provider)
    if (at === null) localStorage.removeItem(key)
    else if (Number.isFinite(Date.parse(at))) localStorage.setItem(key, at)
  } catch {
    return
  }
}

export function formatImportTime(at: string, timezone: string) {
  return new Intl.DateTimeFormat('ru-RU', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: timezone,
  }).format(new Date(at))
}
