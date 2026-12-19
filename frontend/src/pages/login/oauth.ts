import { requestTokens } from '@/shared/api/auth'
import { http } from '@/shared/api/http'

export type LoginProvider = 'yandex' | 'vk'

const origins = { yandex: 'https://oauth.yandex.ru', vk: 'https://id.vk.ru' }

export async function startOAuthLogin(
  provider: LoginProvider,
  signal: AbortSignal,
): Promise<string> {
  const result = await http<{ authorization_url: string }>(`/auth/oauth/${provider}/start`, {
    method: 'POST',
    auth: false,
    signal,
  })
  const url = new URL(result.authorization_url)
  if (
    url.origin !== origins[provider] ||
    url.pathname !== '/authorize' ||
    url.username ||
    url.password
  )
    throw new Error('Некорректный адрес входа.')
  return url.href
}

export function completeOAuthLogin(provider: LoginProvider, code: string) {
  return requestTokens(`/auth/oauth/${provider}/complete`, { code })
}
