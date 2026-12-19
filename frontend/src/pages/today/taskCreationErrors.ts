import { apiError, apiProblem } from '@/shared/api/errors'
import { HttpError } from '@/shared/api/http'
import type { TaskFormErrors } from './taskFormModel'
import { plannerMessage } from '@/shared/lib/plannerText'

const FIELDS = {
  title: 'title',
  description: 'description',
  type: 'type',
  priority: 'priority',
  duration_min: 'durationMin',
  planned_date: 'plannedDate',
  start_at: 'pinnedStartLocal',
  deadline: 'deadlineLocal',
} as const

export function taskWriteFields(error: unknown): TaskFormErrors {
  const fields: TaskFormErrors = {}
  const details = apiProblem(error)?.details.fields
  if (Array.isArray(details)) {
    for (const item of details) {
      if (!item || typeof item.field !== 'string' || typeof item.message !== 'string') continue
      const field = item.field.replace(/^body\./, '')
      if (Object.hasOwn(FIELDS, field))
        fields[FIELDS[field as keyof typeof FIELDS]] = plannerMessage(item.message)
    }
  }
  return fields
}

export class ScheduleReadError extends Error {}

export function taskCreationError(error: unknown): {
  message: string
  fields: TaskFormErrors
  uncertain: boolean
} {
  const fields = taskWriteFields(error)
  if (error instanceof ScheduleReadError)
    return { fields, uncertain: false, message: error.message }
  const code = apiProblem(error)?.code
  if (code === 'SCHEDULE_VERSION_CONFLICT')
    return {
      fields,
      uncertain: false,
      message: 'Расписание изменилось. Проверьте выбранное время и повторите попытку.',
    }
  if (code === 'INTERVAL_OCCUPIED')
    return {
      fields,
      uncertain: false,
      message: 'Выбранное время уже занято. Выберите другой интервал.',
    }
  const uncertain = !(error instanceof HttpError) || error.status >= 500
  return {
    fields,
    uncertain,
    message: uncertain
      ? `${apiError(error)} Задача могла сохраниться. Проверьте список задач перед повторной отправкой.`
      : apiError(error),
  }
}
