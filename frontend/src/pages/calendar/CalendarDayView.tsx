import { apiError } from '@/shared/api/errors'
import type { Task } from '@/shared/model/task'
import { Button } from '@/shared/ui/button/Button'
import { LoadingState } from '@/shared/ui/loading-state/LoadingState'
import { TaskDayList } from '@/pages/today/TaskDayList'
import { ImportedEventCard } from '@/pages/today/ImportedEventCard'
import { useCalendarDay } from './useCalendarDay'
import { CalendarDayAgenda } from './CalendarDayAgenda'
import styles from './CalendarPage.module.css'
import { CalendarCriticalNotice } from './CalendarCriticalNotice'

export function CalendarDayView({
  date,
  now,
  onTaskSelect,
  selectedTaskId,
  onToday,
}: {
  date: string
  now: Date
  onTaskSelect?: (task: Task) => void
  selectedTaskId?: string
  onToday?: () => void
}) {
  const state = useCalendarDay(date)
  if (state.loading) return <LoadingState label="Загружаем расписание дня…" />
  const error = state.error
  if (error)
    return (
      <section className={styles.requestState} role="alert">
        <h2 className="text-heading">Не удалось загрузить день</h2>
        <p>{apiError(error)}</p>
        <Button variant="secondary" onClick={() => void state.refresh()}>
          Повторить загрузку
        </Button>
      </section>
    )
  const data = state.data
  if (!data) return null
  if (data.status === 'missing')
    return (
      <>
        <CalendarCriticalNotice date={date} />
        {data.external_events?.length ? (
          <section aria-label="События календаря">
            {data.external_events.map((event) => (
              <ImportedEventCard
                key={event.id}
                event={event}
                date={date}
                timezone={data.timezone}
              />
            ))}
          </section>
        ) : (
          <section className={styles.requestState} role="status">
            <h2 className="text-heading">План на этот день ещё не сохранён</h2>
            <p>Занятость и свободные интервалы появятся после составления расписания.</p>
          </section>
        )}
        <TaskDayList
          title="Задачи на этот день"
          tasks={state.tasks}
          onTaskSelect={onTaskSelect}
          selectedTaskId={selectedTaskId}
        />
      </>
    )
  const placed = new Set(data.schedule.slots.map((slot) => slot.task_id))
  const unplaced = state.tasks.filter((task) => !placed.has(task.id))
  return (
    <div className={styles.dayView}>
      <CalendarDayAgenda
        data={data}
        tasks={state.tasks}
        now={now}
        onTaskSelect={onTaskSelect}
        selectedTaskId={selectedTaskId}
        onToday={onToday}
      />
      <TaskDayList
        title="Задачи без интервала"
        tasks={unplaced}
        onTaskSelect={onTaskSelect}
        selectedTaskId={selectedTaskId}
      />
    </div>
  )
}
