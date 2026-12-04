import { useQueries, useQuery } from '@tanstack/react-query'
import { getCalendarDay } from '@/shared/api/calendar'
import { scheduleKeys, taskKeys } from '@/shared/api/planningKeys'
import { getTask } from '@/shared/api/tasks'
import { useSessionStore } from '@/stores/session'
import { getDayTasks } from '@/pages/today/useTodaySchedule'
import { taskSessionRequest } from '@/pages/today/taskSessionRequest'
import { useCalendarProfile } from './useCalendarProfile'

export function useCalendarDay(date: string) {
  const generation = useSessionStore((state) => state.generation)
  const profile = useCalendarProfile()
  const calendar = useQuery({
    queryKey: [...scheduleKeys.all(generation), 'calendar-day', date, profile],
    queryFn: ({ signal }) =>
      taskSessionRequest(
        generation,
        (requestSignal) => getCalendarDay(date, requestSignal),
        signal,
      ),
    retry: false,
  })
  const tasks = useQuery({
    queryKey: [...taskKeys.day(generation, date), profile],
    queryFn: ({ signal }) =>
      taskSessionRequest(generation, (requestSignal) => getDayTasks(date, requestSignal), signal),
    retry: false,
  })
  const listed = new Set(tasks.data?.map((task) => task.id))
  const saved = calendar.data?.schedule
  const ids = new Set([
    ...(saved?.slots.flatMap((slot) => (slot.task_id ? [slot.task_id] : [])) ?? []),
    ...(saved?.unscheduled.map((item) => item.task_id) ?? []),
  ])
  const missing =
    calendar.isSuccess && tasks.isSuccess && !calendar.isFetching && !tasks.isFetching
      ? [...ids].filter((id) => !listed.has(id))
      : []
  const references = useQueries({
    queries: missing.map((id) => ({
      queryKey: taskKeys.detail(generation, id),
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        taskSessionRequest(generation, (requestSignal) => getTask(id, requestSignal), signal),
      retry: false,
    })),
  })
  return {
    data: calendar.data,
    tasks: [...(tasks.data ?? []), ...references.flatMap((item) => (item.data ? [item.data] : []))],
    loading:
      calendar.isPending ||
      calendar.isFetching ||
      tasks.isPending ||
      tasks.isFetching ||
      references.some((item) => item.isPending || item.isFetching),
    error: calendar.error ?? tasks.error ?? references.find((item) => item.isError)?.error,
    refresh: () =>
      Promise.allSettled([
        calendar.refetch(),
        tasks.refetch(),
        ...references.map((item) => item.refetch()),
      ]),
  }
}
