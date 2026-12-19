import { withSessionLock, type TokenResponse } from '@/shared/api/auth'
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
  return withSessionLock(async () => {
    const result = await http<TokenResponse | { message: string }>('/auth/oauth/yandex/complete', {
      method: 'POST',
      auth: false,
      body: { code },
    })
    if (
      'access_token' in result &&
      result.access_token &&
      result.token_type === 'bearer' &&
      Number.isFinite(result.expires_in) &&
      result.expires_in > 0
    )
      return result
    if ('message' in result && typeof result.message === 'string')
      return { message: result.message }
    throw new Error('Некорректный ответ авторизации.')
  })
}
