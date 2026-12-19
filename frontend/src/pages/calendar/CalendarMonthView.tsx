import { apiError } from '@/shared/api/errors'
import { Button } from '@/shared/ui/button/Button'
import { LoadingState } from '@/shared/ui/loading-state/LoadingState'
import { ProviderLogo } from '@/shared/ui/provider-logo/ProviderLogo'
import { calendarDateLabel } from './calendarNavigation'
import { calendarCriticalLabel, useCalendarCriticalDays } from './useCalendarCriticalDays'
import { useCalendarPeriod } from './useCalendarPeriod'
import taskDotDark from '@/shared/assets/calendar/task-dot-dark.svg'
import taskDotLight from '@/shared/assets/calendar/task-dot-light.svg'
import taskCriticalDark from '@/shared/assets/calendar/task-critical-dark.svg'
import taskCriticalLight from '@/shared/assets/calendar/task-critical-light.svg'
import pageStyles from './CalendarPage.module.css'
import styles from './CalendarMonthView.module.css'

const WEEKDAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']

function TaskMarker({ critical = false }: { critical?: boolean }) {
  return (
    <span className={styles.marker} aria-hidden="true">
      <img className={styles.darkMarker} src={critical ? taskCriticalDark : taskDotDark} alt="" />
      <img
        className={styles.lightMarker}
        src={critical ? taskCriticalLight : taskDotLight}
        alt=""
      />
    </span>
  )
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
  const critical = useCalendarCriticalDays(dates[0], dates.at(-1)!)
  const month = selectedDate.slice(0, 7)
  const marks = new Map(
    !critical.isFetching && !critical.isError
      ? critical.data?.days.map((day) => [day.date, day])
      : [],
  )
  return (
    <div className={styles.month}>
      <div className={styles.surface}>
        <div className={styles.weekdays} aria-hidden="true">
          {WEEKDAYS.map((day) => (
            <span key={day}>{day}</span>
          ))}
        </div>
        <ul className={styles.grid} aria-label="Месячный календарь" aria-busy={state.loading}>
          {state.days.map((day) => {
            if (!day.date.startsWith(month)) return <li key={day.date} aria-hidden="true" />
            const label = calendarDateLabel(day.date, {
              weekday: 'long',
              day: 'numeric',
              month: 'long',
              year: 'numeric',
            })
            const tasksKnown = !state.loading && !state.error && !day.loading && !day.error
            const eventCount = day.data?.external_events?.length ?? 0
            const eventProviders = [
              ...new Set(day.data?.external_events?.map((event) => event.provider)),
            ]
            const hasTasks = tasksKnown && (day.tasks.length > 0 || eventCount > 0)
            const mark = marks.get(day.date)
            const description = [
              tasksKnown
                ? day.tasks.length
                  ? `Есть задачи: ${day.tasks.length}`
                  : eventCount
                    ? ''
                    : 'Нет задач'
                : 'Задачи не загружены',
              eventCount
                ? 'Событий календаря — ' +
                  eventCount +
                  ' · ' +
                  eventProviders
                    .map((provider) =>
                      provider === 'google' ? 'Google Календарь' : 'Яндекс Календарь',
                    )
                    .join(', ')
                : '',
              mark ? calendarCriticalLabel(mark) : '',
            ]
              .filter(Boolean)
              .join('. ')
            return (
              <li key={day.date} data-selected={day.date === selectedDate || undefined}>
                <button
                  type="button"
                  className={styles.date}
                  data-muted={(!hasTasks && !mark) || undefined}
                  data-calendar-date={day.date}
                  aria-label={`Открыть день: ${label}. ${description}`}
                  title={`${label}. ${description}`}
                  aria-current={day.date === today ? 'date' : undefined}
                  onClick={() => onDaySelect(day.date)}
                >
                  <span>{Number(day.date.slice(8))}</span>
                  {hasTasks ? (
                    <span className={styles.dayMarkers}>
                      {day.tasks.length || mark ? <TaskMarker critical={Boolean(mark)} /> : null}
                      {eventProviders.map((provider) => (
                        <ProviderLogo key={provider} service={provider} size={12} />
                      ))}
                    </span>
                  ) : mark ? (
                    <i className={`${styles.diamond} ${styles.dateDiamond}`} aria-hidden="true" />
                  ) : null}
                </button>
                {day.error && !state.error ? (
                  <button
                    className={styles.retry}
                    aria-label={`Повторить загрузку задач: ${label}`}
                    onClick={() => void day.refresh()}
                  >
                    !
                  </button>
                ) : null}
              </li>
            )
          })}
        </ul>
      </div>
      <div className={styles.legend} aria-label="Обозначения календаря">
        <TaskMarker />
        <span>
          {state.days.some((day) => day.data?.external_events?.length)
            ? 'Есть задачи или события'
            : 'Есть задачи'}
        </span>
        <i className={styles.diamond} aria-hidden="true" />
        <span>Отметка у нуля</span>
      </div>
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
      {critical.enabled && (critical.isPending || critical.isFetching) ? (
        <p className={styles.feedback} role="status">
          Проверяем отметки у нуля…
        </p>
      ) : critical.isError ? (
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
