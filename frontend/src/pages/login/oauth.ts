import { restoreSession } from '@/app/session'
import { requestTokens } from '@/shared/api/auth'
import { http } from '@/shared/api/http'
import { useSessionStore } from '@/stores/session'

export const providerNames = { google: 'Google', yandex: 'Яндекс ID', vk: 'VK ID' }
export type LoginProvider = keyof typeof providerNames
export const loginProviders = Object.keys(providerNames) as LoginProvider[]

const endpoints = {
  google: 'https://accounts.google.com/o/oauth2/v2/auth',
  yandex: 'https://oauth.yandex.ru/authorize',
  vk: 'https://id.vk.ru/authorize',
}

export async function startOAuthLogin(
  provider: LoginProvider,
  signal: AbortSignal,
  link = false,
): Promise<string> {
  const operation = link ? 'link/start' : 'start'
  const result = await http<{ authorization_url: string }>(`/auth/oauth/${provider}/${operation}`, {
    method: 'POST',
    auth: link,
    signal,
  })
  const url = new URL(result.authorization_url)
  if (url.origin + url.pathname !== endpoints[provider] || url.username || url.password)
    throw new Error('Некорректный адрес входа.')
  return url.href
}

export function completeOAuthLogin(provider: LoginProvider, code: string) {
  return requestTokens(`/auth/oauth/${provider}/complete`, { code })
}

// Public callback pages bypass SessionGate until credentials are removed from the URL.
export async function requireLinkSession() {
  await restoreSession()
  if (!useSessionStore.getState().accessToken)
    throw new Error('Откройте ссылку в браузере, где вы вошли в аккаунт.')
}

export async function completeOAuthLink(provider: LoginProvider, code: string) {
  await requireLinkSession()
  await http(`/auth/oauth/${provider}/link/complete`, { method: 'POST', body: { code } })
}
