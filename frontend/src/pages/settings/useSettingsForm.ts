import { useEffect, useRef, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { saveSettings, type SettingsDocument } from '@/shared/api/settings'
import { PROFILE_QUERY_KEY } from '@/shared/api/profile'
import { apiError, apiProblem } from '@/shared/api/errors'
import { taskKeys, scheduleKeys } from '@/shared/api/planningKeys'
import { useSessionStore } from '@/stores/session'
import { taskSessionRequest } from '@/pages/today/taskSessionRequest'
import {
  settingsDraft,
  settingsErrors,
  settingsPatch,
  type SettingsDraft,
  type SettingsErrors,
} from './settingsModel'

export function useSettingsForm(document: SettingsDocument, generation: number) {
  const client = useQueryClient()
  const [draft, setDraft] = useState(() => settingsDraft(document))
  const [saved, setSaved] = useState(() => settingsDraft(document))
  const [error, setError] = useState<string | null>(null)
  const [serverErrors, setServerErrors] = useState<SettingsErrors>({})
  const [notice, setNotice] = useState<{ id: number; text: string; error?: boolean } | null>(null)
  const [clock, setClock] = useState(() => new Date())
  const mounted = useRef(true)
  const draftRef = useRef(draft)
  const noticeId = useRef(0)
  const pendingRef = useRef(false)
  const errors = { ...settingsErrors(draft, clock), ...serverErrors }
  const dirty = Object.keys(settingsPatch(draft, saved)).length > 0
  const mutation = useMutation({
    mutationFn: async ({
      snapshot,
      baseline,
    }: {
      snapshot: SettingsDraft
      baseline: SettingsDraft
    }) => {
      const patch = settingsPatch(snapshot, baseline)
      const response = await taskSessionRequest(generation, (signal) => saveSettings(patch, signal))
      if (response.id !== document.id) throw new Error('Сервер вернул настройки другого аккаунта.')
      const planningKeys = [taskKeys.all(generation), scheduleKeys.all(generation), ['biorhythms']]
      await Promise.all(planningKeys.map((queryKey) => client.cancelQueries({ queryKey })))
      if (
        useSessionStore.getState().generation !== generation ||
        !useSessionStore.getState().accessToken
      )
        throw new DOMException('Сессия изменилась', 'AbortError')
      useSessionStore.getState().applyProfile(response)
      client.setQueryData([...PROFILE_QUERY_KEY, generation], response)
      client.setQueryData(['settings', generation], response)
      for (const queryKey of planningKeys) void client.invalidateQueries({ queryKey })
      return response
    },
    retry: false,
    onSuccess: (response, { snapshot }) => {
      if (!mounted.current || useSessionStore.getState().generation !== generation) return
      const next = settingsDraft(response)
      setSaved(next)
      setDraft((current) => {
        const merged = { ...next }
        for (const key of Object.keys(current) as (keyof SettingsDraft)[]) {
          if (JSON.stringify(current[key]) !== JSON.stringify(snapshot[key]))
            Object.assign(merged, { [key]: current[key] })
        }
        draftRef.current = merged
        return merged
      })
      setError(null)
      setServerErrors({})
      setNotice({ id: ++noticeId.current, text: 'Настройки сохранены' })
    },
    onError: (reason) => {
      if (!mounted.current || useSessionStore.getState().generation !== generation) return
      const problem = apiProblem(reason)
      const message =
        problem?.code === 'PROFILE_SCHEDULE_CONFLICT'
          ? `${apiError(reason)}${typeof problem.details.planned_date === 'string' ? ` (${problem.details.planned_date.split('-').reverse().join('.')})` : ''}. Проверьте режим и закреплённые задачи, затем повторите сохранение.`
          : apiError(reason)
      const fields: SettingsErrors = {}
      if (Array.isArray(problem?.details.fields)) {
        for (const value of problem.details.fields) {
          if (
            value &&
            typeof value === 'object' &&
            typeof value.field === 'string' &&
            typeof value.message === 'string'
          ) {
            const key = value.field.replace(/^body\./, '') as keyof SettingsDraft
            if (Object.hasOwn(draftRef.current, key)) fields[key] = value.message
          }
        }
      }
      setServerErrors(fields)
      setError(message)
      setNotice({ id: ++noticeId.current, text: 'Не удалось сохранить настройки', error: true })
    },
    onSettled: () => {
      pendingRef.current = false
    },
  })
  const save = () => {
    const snapshot = draftRef.current
    setClock(new Date())
    if (
      pendingRef.current ||
      Object.keys(settingsErrors(snapshot, new Date())).length ||
      !Object.keys(settingsPatch(snapshot, saved)).length
    )
      return
    pendingRef.current = true
    setError(null)
    setServerErrors({})
    mutation.mutate({ snapshot, baseline: saved })
  }
  const saveRef = useRef(save)
  useEffect(() => {
    saveRef.current = save
  })
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  const valid = Object.keys(errors).length === 0
  useEffect(() => {
    if (!dirty || !valid || mutation.isPending || error) return
    const timer = window.setTimeout(() => saveRef.current(), 1000)
    return () => window.clearTimeout(timer)
  }, [draft, saved, dirty, valid, mutation.isPending, error])
  useEffect(() => {
    if (!dirty && !mutation.isPending) return
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty, mutation.isPending])
  const update = <K extends keyof SettingsDraft>(key: K, value: SettingsDraft[K]) => {
    setDraft((current) => {
      const next = { ...current, [key]: value }
      draftRef.current = next
      return next
    })
    setClock(new Date())
    setError(null)
    setServerErrors({})
    setNotice(null)
  }
  return {
    draft,
    update,
    errors,
    dirty,
    pending: mutation.isPending,
    error,
    save,
    notice,
    dismiss: () => setNotice(null),
  }
}
