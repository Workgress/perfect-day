import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useLocation, useNavigate, useParams } from 'react-router'
import { paths, calendarTaskPath, calendarEditTaskPath } from '@/app/router/paths'
import { apiError, apiProblem } from '@/shared/api/errors'
import { getTask } from '@/shared/api/tasks'
import { getCalendarDay } from '@/shared/api/calendar'
import { scheduleKeys, taskKeys } from '@/shared/api/planningKeys'
import { useSessionStore } from '@/stores/session'
import type { Task } from '@/shared/model/task'
import { Button } from '@/shared/ui/button/Button'
import { FormMessage } from '@/shared/ui/form-field/FormField'
import { LoadingState } from '@/shared/ui/loading-state/LoadingState'
import { taskSessionRequest } from '@/pages/today/taskSessionRequest'
import { SavedTaskEditor } from '@/pages/today/SavedTaskEditor'
import { timelineClock } from '@/pages/today/timelineModel'
import { calendarDateLabel } from './calendarNavigation'
import { CalendarEventDialog } from './CalendarEventDialog'
import styles from './CalendarEventDialog.module.css'

export function CalendarTaskPage() {
  return <CalendarTaskRoute editing={false} />
}
export function CalendarEditTaskPage() {
  return <CalendarTaskRoute editing />
}

function CalendarTaskRoute({ editing }: { editing: boolean }) {
  const { taskId = '' } = useParams()
  const generation = useSessionStore((state) => state.generation)
  return (
    <CalendarTaskContent
      key={`${generation}:${taskId}`}
      id={taskId}
      generation={generation}
      editing={editing}
    />
  )
}

function CalendarTaskContent({
  id,
  generation,
  editing,
}: {
  id: string
  generation: number
  editing: boolean
}) {
  const navigate = useNavigate()
  const location = useLocation()
  const client = useQueryClient()
  const timezone = useSessionStore((state) => state.timezone)
  const user = useSessionStore((state) => state.user)
  const query = useQuery({
    queryKey: taskKeys.detail(generation, id),
    queryFn: ({ signal }) =>
      taskSessionRequest(generation, (requestSignal) => getTask(id, requestSignal), signal),
    retry: false,
    refetchOnMount: 'always',
  })
  const task = query.data
  const plan = useQuery({
    queryKey: [...scheduleKeys.all(generation), 'calendar-day', task?.planned_date ?? ''],
    queryFn: ({ signal }) =>
      taskSessionRequest(
        generation,
        (requestSignal) => getCalendarDay(task!.planned_date, requestSignal),
        signal,
      ),
    enabled: !!task && !editing,
    retry: false,
  })
  const route = (pathname: string, state = location.state) =>
    navigate({ pathname, search: location.search, hash: location.hash }, { replace: true, state })
  const close = () => {
    const origin = location.state?.calendarTaskOrigin
    const target = `${paths.calendar}${location.search}${location.hash}`
    if (origin?.generation === generation && origin?.returnTo === target) navigate(-1)
    else route(paths.calendar, null)
  }
  const invalidate = () => {
    void client.invalidateQueries({ queryKey: taskKeys.lists(generation) })
    void client.invalidateQueries({ queryKey: scheduleKeys.all(generation) })
  }
  const fresh = (value: Task) => {
    if (useSessionStore.getState().generation !== generation) return
    client.setQueryData(taskKeys.detail(generation, id), value)
  }
  if (!task || !query.isFetchedAfterMount || query.isError)
    return (
      <CalendarEventDialog title="Задача" taskId={id} onClose={close}>
        {location.state?.calendarTaskSaved ? (
          <p className={styles.success} role="status">
            Изменения сохранены.
          </p>
        ) : null}
        {query.isError ? (
          <div className={styles.feedback}>
            <FormMessage>
              {apiProblem(query.error)?.code === 'TASK_NOT_FOUND'
                ? 'Задача удалена или недоступна.'
                : apiError(query.error)}
            </FormMessage>
            <Button variant="secondary" onClick={() => void query.refetch()}>
              Повторить загрузку задачи
            </Button>
          </div>
        ) : (
          <LoadingState label="Загружаем задачу…" />
        )}
      </CalendarEventDialog>
    )
  if (editing)
    return (
      <SavedTaskEditor
        task={task}
        generation={generation}
        context={{
          timezone,
          workStart: user?.workStart ?? '08:00',
          workEnd: user?.workEnd ?? '18:00',
        }}
        onClose={() => route(calendarTaskPath(id))}
        onFresh={(value) => {
          fresh(value)
          invalidate()
        }}
        onSaved={(value) => {
          if (useSessionStore.getState().generation !== generation) return
          fresh(value)
          invalidate()
          route(calendarTaskPath(id), { ...location.state, calendarTaskSaved: true })
        }}
      />
    )
  const saved =
    !plan.isError && !plan.isFetching && plan.data?.status === 'saved' ? plan.data : undefined
  const slots =
    saved?.schedule.slots
      .filter((slot) => slot.task_id === task.id)
      .sort((a, b) => Date.parse(a.start_at) - Date.parse(b.start_at)) ?? []
  const dateLabel = calendarDateLabel(task.planned_date, { day: 'numeric', month: 'long' })
  const time = slots
    .map(
      (slot) =>
        `${timelineClock(Date.parse(slot.start_at), saved!.timezone)}–${timelineClock(Date.parse(slot.end_at), saved!.timezone)}`,
    )
    .join(', ')
  const status =
    task.status === 'done'
      ? 'Выполнено'
      : task.status === 'skipped'
        ? 'Пропущено'
        : task.actual_start
          ? 'Задача начата'
          : task.is_pinned
            ? 'Время закреплено'
            : slots.length
              ? 'Запланировано'
              : task.status === 'scheduled'
                ? 'Запланировано'
                : 'Без времени'
  return (
    <CalendarEventDialog title={task.title} taskId={id} onClose={close}>
      <p className={styles.meta}>
        {dateLabel}
        {time
          ? ` · ${time}`
          : !plan.isPending && !plan.isFetching && !plan.isError
            ? ' · время не назначено'
            : ''}
      </p>
      {saved && saved.timezone !== timezone ? (
        <p className={styles.meta}>Время плана: {saved.timezone}</p>
      ) : null}
      <div className={styles.status}>
        <p className={styles.meta}>{status}</p>
        <Button
          variant="ghost"
          size="s"
          onClick={() =>
            route(calendarEditTaskPath(id), { ...location.state, calendarTaskSaved: false })
          }
        >
          Изменить
        </Button>
      </div>
      {plan.isPending || plan.isFetching ? (
        <p className={styles.meta} role="status">
          Загружаем время задачи…
        </p>
      ) : plan.isError ? (
        <div className={styles.feedback} role="alert">
          <p>Не удалось загрузить время задачи. {apiError(plan.error)}</p>
          <Button variant="secondary" size="s" onClick={() => void plan.refetch()}>
            Повторить загрузку времени
          </Button>
        </div>
      ) : null}
      {location.state?.calendarTaskSaved ? (
        <p className={styles.success} role="status">
          Изменения сохранены.
        </p>
      ) : null}
    </CalendarEventDialog>
  )
}
