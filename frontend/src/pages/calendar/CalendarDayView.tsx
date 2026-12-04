import { apiError } from '@/shared/api/errors'
import type { DailySchedule } from '@/shared/model/schedule'
import { useSessionStore } from '@/stores/session'
import { Button } from '@/shared/ui/button/Button'
import { LoadingState } from '@/shared/ui/loading-state/LoadingState'
import { DailyTimeline } from '@/pages/today/DailyTimeline'
import { TaskDayList } from '@/pages/today/TaskDayList'
import { timelineDuration } from '@/pages/today/timelineModel'
import { useCalendarDay } from './useCalendarDay'
import styles from './CalendarPage.module.css'

export function CalendarDayView({ date, now }: { date: string; now: Date }) {
  const user = useSessionStore((state) => state.user)
  const state = useCalendarDay(date)
  if (state.loading) return <LoadingState label="Загружаем расписание дня…" />
  const error =
    state.error ??
    (!user?.workStart || !user?.workEnd
      ? new Error('Не удалось получить рабочие часы профиля. Обновите страницу.')
      : null)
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
        <section className={styles.requestState} role="status">
          <h2 className="text-heading">План на этот день ещё не сохранён</h2>
          <p>Занятость и свободные интервалы появятся после составления расписания.</p>
        </section>
        <TaskDayList title="Задачи на этот день" tasks={state.tasks} />
      </>
    )
  const day: DailySchedule = {
    date,
    timezone: data.timezone,
    work_start: user!.workStart!,
    work_end: user!.workEnd!,
    schedule: { id: data.schedule.id, version: data.schedule.version },
    tasks: state.tasks,
    slots: data.schedule.slots,
    unscheduled_task_ids: data.schedule.unscheduled.map((item) => item.task_id),
  }
  const placed = new Set(day.slots.map((slot) => slot.task_id))
  const unplaced = day.tasks.filter((task) => !placed.has(task.id))
  return (
    <div className={styles.dayView}>
      <div className={styles.occupancy} aria-label="Занятость дня">
        <p>
          Занято задачами <strong>{timelineDuration(data.occupancy.busy_min)}</strong>
        </p>
        <p>
          Свободно <strong>{timelineDuration(data.occupancy.free_min)}</strong>
        </p>
        <span>Время плана: {data.timezone}</span>
      </div>
      <DailyTimeline day={day} now={now} variant="calendar" freeWindows={data.free_windows} />
      <TaskDayList title="Задачи без интервала" tasks={unplaced} />
    </div>
  )
}
