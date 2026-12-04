import { resolveLocalDateTime } from '@/shared/lib/dateTime'
import type { DailySchedule } from '@/shared/model/schedule'
import type { Task } from '@/shared/model/task'

export const DRAG_STEP_MS = 5 * 60_000

export function canDragTask(day: DailySchedule, task: Task, now: Date) {
  const own = day.slots.filter((slot) => slot.kind === 'task' && slot.task_id === task.id)
  return (
    task.status === 'scheduled' &&
    !task.actual_start &&
    task.planned_date === day.date &&
    own.length > 0 &&
    own.every((slot) => Date.parse(slot.start_at) > now.getTime())
  )
}

export function timelineDrop(day: DailySchedule, task: Task, proposed: number, now: Date) {
  const workStart = resolveLocalDateTime(`${day.date}T${day.work_start.slice(0, 5)}`, day.timezone)
  const workEnd = resolveLocalDateTime(`${day.date}T${day.work_end.slice(0, 5)}`, day.timezone)
  if (workStart.status !== 'valid' || workEnd.status !== 'valid' || !Number.isFinite(proposed))
    return { start: proposed, error: 'Не удалось определить рабочее время.' }
  const min = Math.ceil(Math.max(workStart.instant, now.getTime()) / DRAG_STEP_MS) * DRAG_STEP_MS
  const max =
    Math.floor((workEnd.instant - task.duration_min * 60_000) / DRAG_STEP_MS) * DRAG_STEP_MS
  if (min > max) return { start: proposed, error: 'В рабочем дне недостаточно времени для задачи.' }
  const start = Math.max(min, Math.min(max, Math.round(proposed / DRAG_STEP_MS) * DRAG_STEP_MS))
  const end = start + task.duration_min * 60_000
  const byId = new Map(day.tasks.map((item) => [item.id, item]))
  const occupied = day.slots.some((slot) => {
    if (slot.kind === 'task' && slot.task_id === task.id) return false
    if (slot.kind === 'break' && Date.parse(slot.start_at) > now.getTime()) return false
    if (slot.kind === 'task' && byId.get(slot.task_id)?.status === 'skipped' && !slot.is_pinned)
      return false
    return start < Date.parse(slot.end_at) && end > Date.parse(slot.start_at)
  })
  return { start, error: occupied ? 'Это время занято. Выберите свободное место.' : null }
}
