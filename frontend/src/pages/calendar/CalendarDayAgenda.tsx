import { Fragment } from 'react'
import { localDate } from '@/shared/lib/dateTime'
import type { CalendarDay } from '@/shared/model/calendar'
import { TASK_TYPES, type Task } from '@/shared/model/task'
import { CheckIcon } from '@/shared/ui/icon/icons'
import { Button } from '@/shared/ui/button/Button'
import { timelineClock } from '@/pages/today/timelineModel'
import { ImportedEventCard } from '@/pages/today/ImportedEventCard'
import { CalendarTaskButton } from './CalendarTaskButton'
import { calendarDateLabel } from './calendarNavigation'
import styles from './CalendarDayAgenda.module.css'
import { CalendarCriticalNotice } from './CalendarCriticalNotice'

const SYSTEM_TITLES = {
  break: 'Перерыв, прогулка',
  lunch: 'Обед',
  rest: 'Отдых',
  history: 'Прошедший интервал',
}

export function CalendarDayAgenda({
  data,
  tasks,
  now,
  onTaskSelect,
  selectedTaskId,
  onToday,
}: {
  data: Extract<CalendarDay, { status: 'saved' }>
  tasks: Task[]
  now: Date
  onTaskSelect?: (task: Task) => void
  selectedTaskId?: string
  onToday?: () => void
}) {
  const byId = new Map(tasks.map((task) => [task.id, task]))
  const slots = [...data.schedule.slots, ...(data.external_events ?? [])].sort((a, b) => {
    if (!a.start_at) return b.start_at ? -1 : 0
    if (!b.start_at) return 1
    return Date.parse(a.start_at) - Date.parse(b.start_at)
  })
  const today = localDate(now, data.timezone) === data.date
  const nowIndex = slots.findIndex(
    (slot) => slot.start_at && Date.parse(slot.start_at) > now.getTime(),
  )
  const showNow = today && slots.length > 0
  const timeMarker = (
    <li className={styles.now} aria-label={`Сейчас ${timelineClock(now.getTime(), data.timezone)}`}>
      <span>{timelineClock(now.getTime(), data.timezone)}</span>
      <i aria-hidden="true" />
    </li>
  )
  const hours = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 }).format(
    data.occupancy.busy_min / 60,
  )
  const count = tasks.length
  const noun =
    count % 10 === 1 && count % 100 !== 11
      ? 'задача'
      : count % 10 >= 2 && count % 10 <= 4 && (count % 100 < 12 || count % 100 > 14)
        ? 'задачи'
        : 'задач'
  return (
    <section className={styles.agenda} aria-label="Расписание дня">
      <div className={styles.dateRow}>
        <h2>{calendarDateLabel(data.date, { weekday: 'short', day: 'numeric', month: 'long' })}</h2>
        {today ? (
          <span className={styles.badge}>Сегодня</span>
        ) : onToday ? (
          <Button variant="secondary" className={styles.today} onClick={onToday}>
            К сегодня
          </Button>
        ) : null}
      </div>
      <p className={styles.summary}>
        {count} {noun} · {hours} ч запланировано
      </p>
      <CalendarCriticalNotice date={data.date} />
      {slots.length ? (
        <ol className={styles.events}>
          {slots.map((slot, index) => {
            if ('provider' in slot)
              return (
                <Fragment key={slot.id}>
                  {showNow && nowIndex === index ? timeMarker : null}
                  <li className={styles.row}>
                    <span className={styles.clock}>
                      {slot.start_at
                        ? timelineClock(Date.parse(slot.start_at), data.timezone)
                        : 'День'}
                    </span>
                    <ImportedEventCard event={slot} date={data.date} timezone={data.timezone} />
                  </li>
                </Fragment>
              )
            const task = slot.task_id ? byId.get(slot.task_id) : undefined
            const title =
              task?.title ?? (slot.kind !== 'task' ? SYSTEM_TITLES[slot.kind] : 'Задача')
            const start = timelineClock(Date.parse(slot.start_at), data.timezone)
            const time = `${start}–${timelineClock(Date.parse(slot.end_at), data.timezone)}`
            const status =
              task?.status === 'done'
                ? 'выполнено'
                : task?.status === 'skipped'
                  ? 'пропущено'
                  : task
                    ? TASK_TYPES[task.type].toLowerCase()
                    : 'отдых'
            const content = (
              <>
                <div className={styles.eventTitle}>
                  <span>{title}</span>
                  {task?.status === 'done' ? <CheckIcon size={16} /> : null}
                </div>
                <p className={styles.meta}>
                  {time} · {status}
                </p>
              </>
            )
            return (
              <Fragment key={slot.id}>
                {showNow && nowIndex === index ? timeMarker : null}
                <li className={styles.row}>
                  <time className={styles.clock} dateTime={slot.start_at}>
                    {start}
                  </time>
                  {task ? (
                    <CalendarTaskButton
                      task={task}
                      onSelect={onTaskSelect}
                      selectedTaskId={selectedTaskId}
                      className={styles.event}
                      label={`${title}. ${time}. ${status}.`}
                      fallback="article"
                    >
                      {content}
                    </CalendarTaskButton>
                  ) : (
                    <article
                      className={styles.event}
                      data-type="rest"
                      data-kind={slot.kind}
                      aria-label={`${title}. ${time}. ${status}.`}
                    >
                      {content}
                    </article>
                  )}
                </li>
              </Fragment>
            )
          })}
          {showNow && nowIndex === -1 ? timeMarker : null}
        </ol>
      ) : (
        <p className={styles.empty}>На этот день нет запланированных событий</p>
      )}
    </section>
  )
}
