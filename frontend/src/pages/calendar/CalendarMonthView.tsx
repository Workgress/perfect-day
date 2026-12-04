import { Fragment, useEffect, useRef, useState } from 'react'
import { apiError } from '@/shared/api/errors'
import { TASK_TYPES, type Task } from '@/shared/model/task'
import type { CalendarDay } from '@/shared/model/calendar'
import { Button } from '@/shared/ui/button/Button'
import { CheckIcon, XIcon } from '@/shared/ui/icon/icons'
import { LoadingState } from '@/shared/ui/loading-state/LoadingState'
import { timelineClock, timelineDuration } from '@/pages/today/timelineModel'
import { calendarDateLabel } from './calendarNavigation'
import { useCalendarPeriod } from './useCalendarPeriod'
import pageStyles from './CalendarPage.module.css'
import styles from './CalendarMonthView.module.css'

const WEEKDAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
const PREVIEW_COUNT = 3

function monthTasks(tasks: Task[], data: CalendarDay | undefined) {
  const times = new Map<string, number>()
  data?.schedule?.slots.forEach((slot) => {
    if (slot.task_id)
      times.set(
        slot.task_id,
        Math.min(times.get(slot.task_id) ?? Infinity, Date.parse(slot.start_at)),
      )
  })
  return [...tasks].sort(
    (a, b) =>
      (times.get(a.id) ?? Infinity) - (times.get(b.id) ?? Infinity) ||
      a.title.localeCompare(b.title, 'ru-RU'),
  )
}

function taskTime(task: Task, day: CalendarDay | undefined) {
  const slot = day?.schedule?.slots
    .filter((slot) => slot.task_id === task.id)
    .sort((a, b) => Date.parse(a.start_at) - Date.parse(b.start_at))[0]
  return slot && day ? timelineClock(Date.parse(slot.start_at), day.timezone) : 'Без времени'
}

export function CalendarMonthView({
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
  const state = useCalendarPeriod(dates, true)
  const [expandedDate, setExpandedDate] = useState<string | null>(null)
  const panelRef = useRef<HTMLLIElement>(null)
  const rootRef = useRef<HTMLDivElement>(null)
  const month = selectedDate.slice(0, 7)
  const visibleDays = state.days.filter((day) => day.date.startsWith(month))
  const known = visibleDays.filter((day) => day.data?.status === 'saved')
  const busy = known.reduce((sum, day) => sum + (day.data?.occupancy?.busy_min ?? 0), 0)
  const free = known.reduce((sum, day) => sum + (day.data?.occupancy?.free_min ?? 0), 0)
  const missing = visibleDays.filter((day) => day.data?.status === 'missing').length
  const expanded = state.days.find((day) => day.date === expandedDate)
  const expandedTasks = expanded ? monthTasks(expanded.tasks, expanded.data) : []
  useEffect(() => {
    if (expandedDate) panelRef.current?.scrollIntoView?.({ block: 'nearest' })
  }, [expandedDate])
  const close = () => {
    const date = expandedDate
    setExpandedDate(null)
    rootRef.current
      ?.querySelector<HTMLButtonElement>(`[data-month-expand="${date}"]`)
      ?.focus({ preventScroll: true })
  }
  return (
    <div
      ref={rootRef}
      className={styles.month}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && expandedDate) {
          event.preventDefault()
          close()
        }
      }}
    >
      {state.data && !state.loading && !state.error ? (
        <div className={pageStyles.occupancy} aria-label="Занятость месяца">
          {known.length ? (
            <>
              <p>
                Занято задачами <strong>{timelineDuration(busy)}</strong>
              </p>
              <p>
                Свободно <strong>{timelineDuration(free)}</strong>
              </p>
            </>
          ) : null}
          {missing ? <span>Дней без плана: {missing}</span> : null}
        </div>
      ) : null}
      <div className={styles.weekdays} aria-hidden="true">
        {WEEKDAYS.map((day) => (
          <span key={day}>{day}</span>
        ))}
      </div>
      <ul className={styles.grid} aria-label="Месячный календарь" aria-busy={state.loading}>
        {state.days.map((day, index) => {
          const label = calendarDateLabel(day.date, {
            weekday: 'long',
            day: 'numeric',
            month: 'long',
            year: 'numeric',
          })
          const tasks = monthTasks(day.tasks, day.data)
          const isExpanded = expandedDate === day.date
          const percent = day.data?.occupancy?.load_factor
          const remaining = Math.max(0, tasks.length - PREVIEW_COUNT)
          const rowEnd = index % 7 === 6 || index === dates.length - 1
          const panelInRow =
            rowEnd &&
            expandedDate &&
            dates.slice(index - (index % 7), index + 1).includes(expandedDate)
          return (
            <Fragment key={day.date}>
              <li
                className={styles.cell}
                data-outside={!day.date.startsWith(month) || undefined}
                data-selected={day.date === selectedDate || undefined}
                data-expanded={isExpanded || undefined}
              >
                <button
                  type="button"
                  className={styles.date}
                  aria-label={`Открыть день: ${label}`}
                  aria-current={day.date === today ? 'date' : undefined}
                  onClick={() => onDaySelect(day.date)}
                >
                  <span>{Number(day.date.slice(8))}</span>
                  {day.date.endsWith('-01') ? (
                    <small>{calendarDateLabel(day.date, { month: 'short' })}</small>
                  ) : null}
                </button>
                {state.loading ? (
                  <p className={styles.state}>Загрузка…</p>
                ) : state.error ? (
                  <p className={styles.state}>Нет данных</p>
                ) : (
                  <>
                    {day.data?.status === 'saved' ? (
                      percent !== null && percent !== undefined ? (
                        <div
                          className={styles.occupancy}
                          role="meter"
                          aria-label={`Занятость: ${label}`}
                          aria-valuemin={0}
                          aria-valuemax={100}
                          aria-valuenow={Math.round(percent * 100)}
                          aria-valuetext={`Занято ${timelineDuration(day.data.occupancy.busy_min)}, свободно ${timelineDuration(day.data.occupancy.free_min)}`}
                          title={`Занято ${timelineDuration(day.data.occupancy.busy_min)} из ${timelineDuration(day.data.occupancy.capacity_min)}`}
                        >
                          <span className={styles.track}>
                            <i style={{ width: `${percent * 100}%` }} />
                          </span>
                          <span className={styles.percent}>{Math.round(percent * 100)} %</span>
                        </div>
                      ) : (
                        <p className={styles.state}>Нет рабочих часов</p>
                      )
                    ) : (
                      <p className={styles.state}>Нет плана</p>
                    )}
                    {day.loading ? (
                      <p className={styles.state}>Задачи…</p>
                    ) : day.error ? (
                      <button
                        type="button"
                        className={styles.retry}
                        aria-label={`Повторить загрузку задач: ${label}`}
                        onClick={() => void day.refresh()}
                      >
                        Повторить
                      </button>
                    ) : (
                      <>
                        <ul className={styles.preview} aria-label={`Задачи: ${label}`}>
                          {tasks.slice(0, PREVIEW_COUNT).map((task) => (
                            <li
                              key={task.id}
                              className={styles.task}
                              data-type={task.type}
                              data-status={task.status}
                              title={`${task.title} · ${taskTime(task, day.data)} · ${timelineDuration(task.duration_min)}`}
                              aria-label={`${task.title}. ${taskTime(task, day.data)}. ${TASK_TYPES[task.type]}.`}
                            >
                              <i aria-hidden="true" />
                              <span className={styles.taskName}>{task.title}</span>
                            </li>
                          ))}
                        </ul>
                        {!tasks.length && day.data?.status === 'saved' ? (
                          <p className={styles.state}>Нет задач</p>
                        ) : null}
                        {tasks.length ? (
                          <button
                            type="button"
                            className={styles.more}
                            data-month-expand={day.date}
                            data-overflow={remaining > 0}
                            aria-label={`${isExpanded ? 'Скрыть' : 'Показать'} все задачи: ${label}. Всего: ${tasks.length}`}
                            aria-expanded={isExpanded}
                            aria-controls={isExpanded ? `month-tasks-${day.date}` : undefined}
                            onClick={() => setExpandedDate(isExpanded ? null : day.date)}
                          >
                            <span className={styles.fullLabel}>
                              {isExpanded ? 'Скрыть' : `Ещё ${remaining}`}
                            </span>
                            <span className={styles.compactLabel}>
                              {isExpanded ? '−' : remaining ? `+${remaining}` : tasks.length}
                            </span>
                          </button>
                        ) : null}
                      </>
                    )}
                  </>
                )}
              </li>
              {panelInRow && expanded ? (
                <li id={`month-tasks-${expandedDate}`} ref={panelRef} className={styles.panel}>
                  <section
                    aria-label={`Все задачи: ${calendarDateLabel(expanded.date, { day: 'numeric', month: 'long', year: 'numeric' })}`}
                  >
                    <header className={styles.panelHeader}>
                      <h3 className="text-heading">
                        {calendarDateLabel(expanded.date, {
                          weekday: 'long',
                          day: 'numeric',
                          month: 'long',
                        })}
                      </h3>
                      <Button
                        variant="ghost"
                        size="s"
                        aria-label="Скрыть список задач"
                        onClick={close}
                      >
                        <XIcon size={16} />
                      </Button>
                    </header>
                    <ul className={styles.fullList}>
                      {expandedTasks.map((task) => (
                        <li key={task.id} data-type={task.type} data-status={task.status}>
                          <span className={styles.taskTime}>{taskTime(task, expanded.data)}</span>
                          <div>
                            <p>
                              {task.title}
                              {task.status === 'done' ? <CheckIcon size={14} /> : null}
                            </p>
                            <span>
                              {TASK_TYPES[task.type]} · {timelineDuration(task.duration_min)}
                            </span>
                          </div>
                        </li>
                      ))}
                    </ul>
                    <Button variant="secondary" size="s" onClick={() => onDaySelect(expanded.date)}>
                      Открыть день
                    </Button>
                  </section>
                </li>
              ) : null}
            </Fragment>
          )
        })}
      </ul>
      {state.loading ? (
        <LoadingState label="Загружаем расписание месяца…" />
      ) : state.error ? (
        <section className={pageStyles.requestState} role="alert">
          <h2 className="text-heading">Не удалось загрузить месяц</h2>
          <p>{apiError(state.error)}</p>
          <Button variant="secondary" onClick={() => void state.refresh()}>
            Повторить загрузку месяца
          </Button>
        </section>
      ) : null}
    </div>
  )
}
