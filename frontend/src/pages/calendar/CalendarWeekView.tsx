import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { Link } from 'react-router'
import { paths } from '@/app/router/paths'
import { apiError } from '@/shared/api/errors'
import { useSessionStore } from '@/stores/session'
import { localDate } from '@/shared/lib/dateTime'
import { BIORHYTHM_CYCLES, type BiorhythmCycle } from '@/shared/model/biorhythm'
import { TASK_TYPES, type Task } from '@/shared/model/task'
import { Button } from '@/shared/ui/button/Button'
import { LoadingState } from '@/shared/ui/loading-state/LoadingState'
import { CalendarIcon, CheckIcon, LockIcon, PlusIcon, SparklesIcon } from '@/shared/ui/icon/icons'
import { ImportedEventButton } from '@/pages/today/ImportedEventCard'
import { SYSTEM_SLOT_LABELS, timelineClock, timelineDuration } from '@/pages/today/timelineModel'
import { CalendarTaskButton } from './CalendarTaskButton'
import { calendarDateLabel } from './calendarNavigation'
import { useCalendarPeriod } from './useCalendarPeriod'
import { useCalendarBiorhythms } from './useCalendarBiorhythms'
import { calendarCriticalLabel, useCalendarCriticalDays } from './useCalendarCriticalDays'
import {
  decimalHours,
  WEEK_PIXELS_PER_MINUTE,
  layoutWeekRows,
  timedEvents,
  weekMinute,
  weekTimeRange,
  weekNonWorkingIntervals,
} from './calendarWeekModel'
import pageStyles from './CalendarPage.module.css'
import styles from './CalendarWeekView.module.css'

const CYCLES: BiorhythmCycle[] = ['physical', 'emotional', 'intellectual']
const SHORT_CYCLES = { physical: 'Физ.', emotional: 'Эмоц.', intellectual: 'Интел.' }
const TYPES = [
  ['intellectual', 'Интеллектуальные'],
  ['physical', 'Физические'],
  ['creative', 'Творческие и общение'],
  ['routine', 'Рутина'],
  ['rest', 'Отдых'],
]

export function CalendarWeekView({
  dates,
  selectedDate,
  today,
  onDaySelect,
  onTaskSelect,
  selectedTaskId,
  now: providedNow,
  renderHeader,
}: {
  dates: string[]
  selectedDate: string
  today: string
  onDaySelect: (date: string) => void
  onTaskSelect?: (task: Task) => void
  selectedTaskId?: string
  now?: Date
  renderHeader?: (minutes?: number) => ReactNode
}) {
  const [initialNow] = useState(() => new Date())
  const now = providedNow ?? initialNow
  const state = useCalendarPeriod(dates)
  const user = useSessionStore((state) => state.user)
  const timezone = useSessionStore((state) => state.timezone)
  const bio = useCalendarBiorhythms(dates[0], dates.at(-1)!)
  const critical = useCalendarCriticalDays(dates[0], dates.at(-1)!)
  const readings = new Map(
    !bio.isError && !bio.isFetching
      ? bio.data?.points.map((point) => [point.date, point.cycles])
      : [],
  )
  const marks = new Map(
    !critical.isError && !critical.isFetching
      ? critical.data?.days.map((day) => [day.date, day])
      : [],
  )
  const range = weekTimeRange(
    state.days.map((day) => day.data),
    user?.workStart,
    user?.workEnd,
  )
  const currentTimezone = state.days.find((day) => day.date === today)?.data?.timezone ?? timezone
  const allDayCount = Math.max(
    0,
    ...state.days.map(
      (day) => day.data?.external_events?.filter((event) => !event.start_at).length ?? 0,
    ),
  )
  const currentMinute = weekMinute(now.toISOString(), today, currentTimezone)
  const nowTop = (currentMinute - range.start) * WEEK_PIXELS_PER_MINUTE
  const showNow =
    dates.includes(today) &&
    localDate(now, currentTimezone) === today &&
    nowTop >= 0 &&
    nowTop <= range.height
  const scrollRef = useRef<HTMLDivElement>(null)
  const from = dates[0]
  useEffect(() => {
    const scroll = scrollRef.current
    const selected = scroll?.querySelector<HTMLElement>('[data-selected="true"]')
    if (scroll && selected && scroll.scrollWidth > scroll.clientWidth)
      scroll.scrollLeft +=
        selected.getBoundingClientRect().left -
        scroll.getBoundingClientRect().left -
        scroll.clientLeft -
        56 -
        (scroll.clientWidth < 600 ? 0 : (scroll.clientWidth - 56 - selected.clientWidth) / 2)
  }, [from, selectedDate])
  return (
    <div className={styles.week}>
      {renderHeader ? (
        <div className={styles.header}>
          {renderHeader(
            !state.loading && !state.error ? state.data?.occupancy?.busy_min : undefined,
          )}
        </div>
      ) : null}
      <div className={styles.legend} aria-label="Обозначения недельного календаря">
        <div className={styles.legendGroup}>
          {TYPES.map(([type, label]) => (
            <span key={type}>
              <i className={styles.dot} data-type={type} aria-hidden="true" />
              {label}
            </span>
          ))}
        </div>
        <div className={styles.legendGroup}>
          <span>
            <SparklesIcon size={14} />
            Подобрано системой
          </span>
          <span>
            <LockIcon size={14} />
            Закреплено
          </span>
          <span>
            <i className={styles.diamond} aria-hidden="true" />
            Отметка у нуля
          </span>
        </div>
      </div>
      <div
        ref={scrollRef}
        className={styles.scroll}
        role="region"
        aria-label="Недельный календарь"
        aria-busy={state.loading}
        tabIndex={0}
      >
        <div
          className={styles.grid}
          style={
            {
              '--week-height': `${range.height}px`,
              '--all-day-height': `${Math.min(allDayCount, 3) * 36}px`,
            } as CSSProperties
          }
        >
          <div className={styles.axis} aria-hidden="true">
            <div className={styles.ticks}>
              {range.ticks.map((minute) => (
                <span
                  key={minute}
                  className={styles.tick}
                  style={{ top: (minute - range.start) * WEEK_PIXELS_PER_MINUTE }}
                >{`${String(Math.floor(minute / 60)).padStart(2, '0')}:${String(minute % 60).padStart(2, '0')}`}</span>
              ))}
              {showNow ? (
                <span className={styles.nowLabel} style={{ top: nowTop }}>
                  {timelineClock(now.getTime(), currentTimezone)}
                </span>
              ) : null}
            </div>
          </div>
          {state.days.map((day) => {
            const label = calendarDateLabel(day.date, {
              weekday: 'long',
              day: 'numeric',
              month: 'long',
              year: 'numeric',
            })
            const data = day.data,
              cycles = readings.get(day.date),
              mark = marks.get(day.date)
            const taskMap = new Map(day.tasks.map((task) => [task.id, task]))
            const placed = new Set(data?.schedule?.slots.map((slot) => slot.task_id))
            const unplaced = day.tasks.filter((task) => !placed.has(task.id))
            const planned =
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
                  ]
                : []
            const allDay = data?.external_events?.filter((event) => !event.start_at) ?? []
            const rows = data
              ? layoutWeekRows(
                  [
                    ...planned,
                    ...timedEvents(data).map((event) => ({
                      id: 'event-' + event.id,
                      kind: 'event' as const,
                      event,
                      task: undefined,
                      is_pinned: false,
                      start_at: event.start_at,
                      end_at: event.end_at,
                    })),
                  ],
                  data,
                  range.start,
                )
              : []
            const available = !state.loading && !state.error && !day.loading && !day.error
            return (
              <section
                key={day.date}
                className={styles.column}
                aria-label={label}
                data-today={day.date === today || undefined}
                data-selected={day.date === selectedDate || undefined}
              >
                <div className={styles.dayHeading}>
                  <button
                    type="button"
                    className={styles.dayHeader}
                    aria-label={`Открыть день: ${label}`}
                    aria-current={day.date === today ? 'date' : undefined}
                    onClick={() => onDaySelect(day.date)}
                  >
                    <span>{calendarDateLabel(day.date, { weekday: 'short' })}</span>
                    <strong>{Number(day.date.slice(8))}</strong>
                  </button>
                  <div className={styles.cycles} aria-label={`Биоритмы: ${label}`}>
                    {CYCLES.map((cycle) => (
                      <span
                        key={cycle}
                        aria-label={`${BIORHYTHM_CYCLES[cycle].label}: ${cycles ? `${Math.round(cycles[cycle].percent)} %` : 'нет данных'}`}
                      >
                        <i className={styles.dot} data-type={cycle} aria-hidden="true" />
                        {cycles
                          ? `${Math.round(cycles[cycle].percent) > 0 ? '+' : ''}${Math.round(cycles[cycle].percent)}`
                          : '—'}
                      </span>
                    ))}
                  </div>
                  <div
                    className={styles.daySummary}
                    aria-label={`Занятость: ${label}`}
                    title={
                      available && data?.status === 'saved'
                        ? `Занято ${timelineDuration(data.occupancy.busy_min)}, свободно ${timelineDuration(data.occupancy.free_min)}. Время плана: ${data.timezone}`
                        : 'План не сохранён'
                    }
                  >
                    <span className={styles.track}>
                      <i
                        style={{
                          width: `${available && data?.status === 'saved' ? (data.occupancy.load_factor ?? 0) * 100 : 0}%`,
                        }}
                      />
                    </span>
                    <span>
                      {available && data?.status === 'saved'
                        ? decimalHours(data.occupancy.busy_min)
                        : '—'}
                    </span>
                  </div>
                  {mark ? (
                    <Link
                      className={styles.critical}
                      title={calendarCriticalLabel(mark)}
                      aria-label={`${calendarCriticalLabel(mark)}. ${label}`}
                      to={`${paths.biorhythms}?period=week&date=${day.date}`}
                    >
                      <i className={styles.diamond} aria-hidden="true" />
                      {mark.crossings.length === 1
                        ? `${SHORT_CYCLES[mark.crossings[0].cycle]} цикл`
                        : `${mark.level} цикла`}
                    </Link>
                  ) : null}
                </div>
                {allDayCount > 0 && (
                  <div className={styles.allDay}>
                    {allDay.map((event) => (
                      <ImportedEventButton
                        key={event.id}
                        event={event}
                        date={day.date}
                        timezone={data?.timezone ?? timezone}
                        className={styles.interval}
                      >
                        <span className={styles.title}>{event.title || 'Без названия'}</span>
                        <CalendarIcon size={12} />
                      </ImportedEventButton>
                    ))}
                  </div>
                )}
                <div className={styles.body}>
                  {weekNonWorkingIntervals(day.date, user, range).map((interval) => (
                    <div
                      key={interval.top}
                      className={styles.nonWorking}
                      style={interval}
                      data-calendar-non-working
                      aria-hidden="true"
                    />
                  ))}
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
                  ) : data?.status === 'missing' && !data.external_events?.length ? (
                    <p className={styles.message}>План не сохранён</p>
                  ) : data ? (
                    <>
                      <ol className={styles.intervals} aria-label={`Интервалы: ${label}`}>
                        {rows.map(({ row, geometry, lane, lanes }) => {
                          const title =
                            row.kind === 'event'
                              ? row.event.title || 'Без названия'
                              : row.kind === 'free'
                                ? 'Свободно'
                                : (row.task?.title ??
                                  SYSTEM_SLOT_LABELS[row.kind as keyof typeof SYSTEM_SLOT_LABELS])
                          const time = `${timelineClock(Date.parse(row.start_at), data.timezone)}–${timelineClock(Date.parse(row.end_at), data.timezone)}`
                          const duration = timelineDuration(geometry.duration)
                          const Marker =
                            row.kind === 'event'
                              ? CalendarIcon
                              : row.task?.status === 'done'
                                ? CheckIcon
                                : row.is_pinned
                                  ? LockIcon
                                  : Date.parse(row.end_at) > now.getTime() &&
                                      !row.task?.actual_start &&
                                      row.kind !== 'lunch' &&
                                      row.kind !== 'history'
                                    ? SparklesIcon
                                    : null
                          const content =
                            row.kind === 'free' ? (
                              <>
                                <PlusIcon size={14} />
                                <span>
                                  Свободно ·{' '}
                                  {geometry.duration >= 60
                                    ? decimalHours(geometry.duration)
                                    : duration}
                                </span>
                              </>
                            ) : (
                              <>
                                <div className={styles.content}>
                                  <p className={styles.title}>{title}</p>
                                  <span className={styles.time}>{time}</span>
                                </div>
                                {Marker ? <Marker size={12} /> : null}
                              </>
                            )
                          const name = `${title}. ${time}. ${duration}.${row.task ? ` ${TASK_TYPES[row.task.type]}.` : ''}`
                          return (
                            <li
                              key={row.id}
                              className={styles.row}
                              style={{
                                top: geometry.top,
                                height: geometry.height,
                                left:
                                  lanes > 1 ? `calc(${(100 * lane) / lanes}% + 2px)` : undefined,
                                right:
                                  lanes > 1
                                    ? `calc(${(100 * (lanes - lane - 1)) / lanes}% + 2px)`
                                    : undefined,
                              }}
                              data-size={
                                geometry.duration < 20
                                  ? 'tiny'
                                  : geometry.duration <= 30
                                    ? 'short'
                                    : geometry.duration < 60
                                      ? 'medium'
                                      : 'normal'
                              }
                              data-week-start={row.start_at}
                            >
                              {row.kind === 'event' ? (
                                <ImportedEventButton
                                  event={row.event}
                                  date={day.date}
                                  timezone={data.timezone}
                                  className={styles.interval}
                                >
                                  {content}
                                </ImportedEventButton>
                              ) : row.task ? (
                                <CalendarTaskButton
                                  task={row.task}
                                  onSelect={onTaskSelect}
                                  selectedTaskId={selectedTaskId}
                                  className={styles.interval}
                                  label={name}
                                  fallback="article"
                                >
                                  {content}
                                </CalendarTaskButton>
                              ) : (
                                <article
                                  className={styles.interval}
                                  data-kind={row.kind}
                                  data-type="rest"
                                  aria-label={name}
                                  title={name}
                                >
                                  {content}
                                </article>
                              )}
                            </li>
                          )
                        })}
                      </ol>
                      {!rows.length &&
                      !allDay.length &&
                      data.status === 'saved' &&
                      !data.occupancy.capacity_min ? (
                        <p className={styles.message}>Нет доступных рабочих часов</p>
                      ) : null}
                    </>
                  ) : null}
                  {showNow && day.date === today ? (
                    <div
                      className={styles.nowLine}
                      style={{ top: nowTop }}
                      aria-label={`Сейчас ${timelineClock(now.getTime(), currentTimezone)}`}
                    >
                      <i className={styles.nowDot} />
                    </div>
                  ) : null}
                </div>
                {available && unplaced.length ? (
                  <details className={styles.unplaced}>
                    <summary>Без интервала: {unplaced.length}</summary>
                    <ul>
                      {unplaced.map((task) => (
                        <li key={task.id}>
                          <CalendarTaskButton
                            task={task}
                            onSelect={onTaskSelect}
                            selectedTaskId={selectedTaskId}
                            className={styles.unplacedTask}
                            label={task.title}
                          >
                            {task.title}
                          </CalendarTaskButton>
                        </li>
                      ))}
                    </ul>
                  </details>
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
      {bio.enabled && bio.isError ? (
        <div className={styles.feedback} role="status">
          <p>Не удалось загрузить биоритмы недели.</p>
          <Button variant="ghost" size="s" onClick={() => void bio.refetch()}>
            Повторить загрузку биоритмов
          </Button>
        </div>
      ) : null}
      {critical.enabled && critical.isError ? (
        <div className={styles.feedback} role="status">
          <p>Не удалось проверить отметки у нуля.</p>
          <Button variant="ghost" size="s" onClick={() => void critical.refetch()}>
            Повторить проверку
          </Button>
        </div>
      ) : null}
    </div>
  )
}
