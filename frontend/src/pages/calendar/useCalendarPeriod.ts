import { useQueries, useQuery } from '@tanstack/react-query'
import { getCalendarPeriod, getCalendarTasks } from '@/shared/api/calendar'
import { scheduleKeys, taskKeys } from '@/shared/api/planningKeys'
import { getTask } from '@/shared/api/tasks'
import { useSessionStore } from '@/stores/session'
import { getDayTasks } from '@/pages/today/useTodaySchedule'
import { taskSessionRequest } from '@/pages/today/taskSessionRequest'
import type { Task } from '@/shared/model/task'
import { useCalendarProfile } from './useCalendarProfile'

export function useCalendarPeriod(dates: string[], groupTasks = false) {
  const generation = useSessionStore((state) => state.generation)
  const profile = useCalendarProfile()
  const from = dates[0]
  const to = dates.at(-1)!
  const period = useQuery({
    queryKey: [...scheduleKeys.all(generation), 'calendar-period', from, to, profile],
    queryFn: ({ signal }) =>
      taskSessionRequest(
        generation,
        (requestSignal) => getCalendarPeriod(from, to, requestSignal),
        signal,
      ),
    retry: false,
  })
  const lists = useQueries({
    queries: (groupTasks ? [from] : dates).map((date) => ({
      queryKey: groupTasks
        ? [...taskKeys.lists(generation), 'calendar-period', from, to, profile]
        : [...taskKeys.day(generation, date), profile],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        taskSessionRequest(
          generation,
          (requestSignal) =>
            groupTasks
              ? getCalendarTasks(from, to, requestSignal)
              : getDayTasks(date, requestSignal),
          signal,
        ),
      retry: false,
    })),
  })
  const listed = new Set(lists.flatMap((list) => list.data?.map((task) => task.id) ?? []))
  const ids = new Set(
    period.data?.days.flatMap((day) => [
      ...(day.schedule?.slots.flatMap((slot) => (slot.task_id ? [slot.task_id] : [])) ?? []),
      ...(day.schedule?.unscheduled.map((item) => item.task_id) ?? []),
    ]),
  )
  const missing =
    period.isSuccess &&
    !period.isFetching &&
    (!groupTasks || lists.every((list) => !list.isError)) &&
    lists.every((list) => !list.isPending && !list.isFetching)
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
  const tasks = new Map<string, Task>(
    [
      ...lists.flatMap((list) => list.data ?? []),
      ...references.flatMap((item) => (item.data ? [item.data] : [])),
    ].map((task) => [task.id, task]),
  )
  return {
    data: period.data,
    loading:
      period.isPending ||
      period.isFetching ||
      (groupTasks && (lists[0].isPending || lists[0].isFetching)),
    error: period.error ?? (groupTasks ? lists[0].error : null),
    refresh: () =>
      Promise.allSettled([
        period.refetch(),
        ...lists.map((list) => list.refetch()),
        ...references.map((item) => item.refetch()),
      ]),
    days: dates.map((date, index) => {
      const list = lists[groupTasks ? 0 : index]
      const data = period.data?.days[index]
      const needed = new Set([
        ...(data?.schedule?.slots.flatMap((slot) => (slot.task_id ? [slot.task_id] : [])) ?? []),
        ...(data?.schedule?.unscheduled.map((item) => item.task_id) ?? []),
      ])
      const referenced = references.filter((_, refIndex) => needed.has(missing[refIndex]))
      const error = list.error ?? referenced.find((item) => item.isError)?.error
      return {
        date,
        data,
        tasks: [...tasks.values()].filter(
          (task) => task.planned_date === date || needed.has(task.id),
        ),
        loading:
          list.isPending ||
          list.isFetching ||
          referenced.some((item) => item.isPending || item.isFetching) ||
          (!error && [...needed].some((id) => !tasks.has(id))),
        error,
        refresh: () =>
          Promise.allSettled([list.refetch(), ...referenced.map((item) => item.refetch())]),
      }
    }),
  }
}
