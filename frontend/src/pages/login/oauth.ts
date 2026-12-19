import { requestTokens } from '@/shared/api/auth'
import { http } from '@/shared/api/http'

export async function startYandexLogin(signal: AbortSignal): Promise<string> {
  const result = await http<{ authorization_url: string }>('/auth/oauth/yandex/start', {
    method: 'POST',
    auth: false,
    signal,
  })
  const url = new URL(result.authorization_url)
  if (
    url.protocol !== 'https:' ||
    url.hostname !== 'oauth.yandex.ru' ||
    url.username ||
    url.password
  )
    throw new Error('Некорректный адрес входа Яндекс ID.')
  return url.href
}

export function completeYandexLogin(code: string) {
  return requestTokens('/auth/oauth/yandex/complete', { code })
}
