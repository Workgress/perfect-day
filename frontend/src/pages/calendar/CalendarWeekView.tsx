import { useEffect, useRef } from 'react'
import { apiError } from '@/shared/api/errors'
import { TASK_TYPES } from '@/shared/model/task'
import { Button } from '@/shared/ui/button/Button'
import { LoadingState } from '@/shared/ui/loading-state/LoadingState'
import { CheckIcon, ClockIcon, CoffeeIcon, LockIcon, MoonIcon } from '@/shared/ui/icon/icons'
import { SYSTEM_SLOT_LABELS, timelineClock, timelineDuration } from '@/pages/today/timelineModel'
import { calendarDateLabel } from './calendarNavigation'
import { useCalendarPeriod } from './useCalendarPeriod'
import pageStyles from './CalendarPage.module.css'
import styles from './CalendarWeekView.module.css'

export function CalendarWeekView({
  dates,
  selectedDate,
  today,
  onDaySelect,
}: {
  dates: string[]
  selectedDate: string
  today: string
  onDaySelect: (date: string) => void
}) {
  const state = useCalendarPeriod(dates)
  const scrollRef = useRef<HTMLDivElement>(null)
  const from = dates[0]
  useEffect(() => {
    const scroll = scrollRef.current
    const selected = scroll?.querySelector<HTMLElement>('[data-selected="true"]')
    if (scroll && selected)
      scroll.scrollLeft +=
        selected.getBoundingClientRect().left -
        scroll.getBoundingClientRect().left -
        scroll.clientLeft -
        (scroll.clientWidth < 600 ? 0 : (scroll.clientWidth - selected.clientWidth) / 2)
  }, [from, selectedDate])
  return (
    <div className={styles.week}>
      {state.data?.occupancy && !state.loading && !state.error ? (
        <div className={pageStyles.occupancy} aria-label="Занятость недели">
          <p>
            Занято задачами <strong>{timelineDuration(state.data.occupancy.busy_min)}</strong>
          </p>
          <p>
            Свободно <strong>{timelineDuration(state.data.occupancy.free_min)}</strong>
          </p>
          {state.data.missing_days ? <span>Дней без плана: {state.data.missing_days}</span> : null}
        </div>
      ) : null}
      <p className={styles.scrollHint}>
        <span className={styles.swipeHint}>Листайте неделю по горизонтали. </span>
        Нажмите на дату, чтобы открыть день.
      </p>
      <div
        ref={scrollRef}
        className={styles.scroll}
        role="region"
        aria-label="Недельный календарь"
        aria-busy={state.loading}
        tabIndex={0}
      >
        <div className={styles.grid}>
          {state.days.map((day) => {
            const label = calendarDateLabel(day.date, {
              weekday: 'long',
              day: 'numeric',
              month: 'long',
              year: 'numeric',
            })
            const data = day.data
            const taskMap = new Map(day.tasks.map((task) => [task.id, task]))
            const placed = new Set(data?.schedule?.slots.map((slot) => slot.task_id))
            const unplaced = day.tasks.filter((task) => !placed.has(task.id))
            const rows =
              data?.status === 'saved'
                ? [
                    ...data.schedule.slots.map((slot) => ({
                      ...slot,
                      task: slot.task_id ? taskMap.get(slot.task_id) : undefined,
                    })),
                    ...data.free_windows.map((window, index) => ({
                      ...window,
                      id: `free-${index}`,
                      kind: 'free' as const,
                      task: undefined,
                      is_pinned: false,
                    })),
                  ].sort((a, b) => Date.parse(a.start_at) - Date.parse(b.start_at))
                : []
            return (
              <section
                key={day.date}
                className={styles.column}
                aria-label={label}
                data-today={day.date === today || undefined}
                data-selected={day.date === selectedDate || undefined}
              >
                <button
                  type="button"
                  className={styles.dayHeader}
                  aria-label={`Открыть день: ${label}`}
                  aria-current={day.date === today ? 'date' : undefined}
                  onClick={() => onDaySelect(day.date)}
                >
                  <span>{calendarDateLabel(day.date, { weekday: 'short' })}</span>
                  <strong>{Number(day.date.slice(8))}</strong>
                  <span>
                    {day.date === today
                      ? 'Сегодня'
                      : calendarDateLabel(day.date, { month: 'short' })}
                  </span>
                </button>
                {state.loading ? (
                  <p className={styles.message}>Загружаем…</p>
                ) : state.error ? (
                  <p className={styles.message}>Данные недоступны</p>
                ) : day.loading ? (
                  <LoadingState className={styles.loading} label="Загружаем задачи…" />
                ) : day.error ? (
                  <div className={styles.dayError} role="alert">
                    <p>Не удалось загрузить задачи</p>
                    <Button variant="ghost" size="s" onClick={() => void day.refresh()}>
                      Повторить
                    </Button>
                  </div>
                ) : data?.status === 'missing' ? (
                  <div className={styles.body}>
                    <p className={styles.message}>План не сохранён</p>
                    {day.tasks.length ? (
                      <details className={styles.unplaced}>
                        <summary>Задач: {day.tasks.length}</summary>
                        <ul>
                          {day.tasks.map((task) => (
                            <li key={task.id}>{task.title}</li>
                          ))}
                        </ul>
                      </details>
                    ) : null}
                  </div>
                ) : data?.status === 'saved' ? (
                  <>
                    <div className={styles.daySummary}>
                      <span>Занято {timelineDuration(data.occupancy.busy_min)}</span>
                      <span>Свободно {timelineDuration(data.occupancy.free_min)}</span>
                      {data.timezone !== state.data?.timezone ? <span>{data.timezone}</span> : null}
                    </div>
                    <ol className={styles.intervals} aria-label={`Интервалы: ${label}`}>
                      {rows.map((row) => {
                        const title =
                          row.kind === 'free'
                            ? 'Свободно'
                            : (row.task?.title ??
                              SYSTEM_SLOT_LABELS[row.kind as keyof typeof SYSTEM_SLOT_LABELS])
                        const time = `${timelineClock(Date.parse(row.start_at), data.timezone)}–${timelineClock(Date.parse(row.end_at), data.timezone)}`
                        const duration = timelineDuration(
                          (Date.parse(row.end_at) - Date.parse(row.start_at)) / 60_000,
                        )
                        const Marker =
                          row.task?.status === 'done'
                            ? CheckIcon
                            : row.is_pinned
                              ? LockIcon
                              : row.kind === 'break'
                                ? CoffeeIcon
                                : row.kind === 'rest'
                                  ? MoonIcon
                                  : ClockIcon
                        return (
                          <li key={row.id}>
                            <article
                              className={styles.interval}
                              data-kind={row.kind}
                              data-type={row.task?.type ?? 'rest'}
                              data-status={row.task?.status}
                              aria-label={`${title}. ${time}. ${duration}.`}
                              title={`${title}. ${time}. ${duration}.`}
                            >
                              <div className={styles.time}>
                                <span>{time}</span>
                                <Marker size={12} />
                              </div>
                              <p className={styles.title}>{title}</p>
                              <span className={styles.meta}>
                                {duration}
                                {row.task ? ` · ${TASK_TYPES[row.task.type].toLowerCase()}` : ''}
                              </span>
                            </article>
                          </li>
                        )
                      })}
                    </ol>
                    {!data.free_windows.length ? (
                      <p className={styles.message}>
                        {data.occupancy.capacity_min
                          ? 'Нет свободных интервалов'
                          : 'Нет доступных рабочих часов'}
                      </p>
                    ) : null}
                    {unplaced.length ? (
                      <details className={styles.unplaced}>
                        <summary>Без интервала: {unplaced.length}</summary>
                        <ul>
                          {unplaced.map((task) => (
                            <li key={task.id}>{task.title}</li>
                          ))}
                        </ul>
                      </details>
                    ) : null}
                  </>
                ) : null}
              </section>
            )
          })}
        </div>
      </div>
      {state.loading ? (
        <LoadingState label="Загружаем расписание недели…" />
      ) : state.error ? (
        <section className={pageStyles.requestState} role="alert">
          <h2 className="text-heading">Не удалось загрузить неделю</h2>
          <p>{apiError(state.error)}</p>
          <Button variant="secondary" onClick={() => void state.refresh()}>
            Повторить загрузку недели
          </Button>
        </section>
      ) : null}
    </div>
  )
}
