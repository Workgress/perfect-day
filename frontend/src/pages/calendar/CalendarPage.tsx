import { useEffect, useState } from 'react'
import { useLocation, useNavigate, useSearchParams } from 'react-router'
import { localDate } from '@/shared/lib/dateTime'
import { useSessionStore } from '@/stores/session'
import { Button } from '@/shared/ui/button/Button'
import { ChevronLeftIcon, ChevronRightIcon } from '@/shared/ui/icon/icons'
import { PageHeader } from '@/shared/ui/page-header/PageHeader'
import * as Segment from '@/shared/ui/segment/Segment'
import {
  CALENDAR_VIEWS,
  MAX_CALENDAR_DATE,
  MIN_CALENDAR_DATE,
  calendarDateLabel,
  calendarDates,
  calendarPeriodLabel,
  shiftCalendarDate,
  validCalendarDate,
  type CalendarView,
} from './calendarNavigation'
import styles from './CalendarPage.module.css'
import { CalendarDayView } from './CalendarDayView'
import { CalendarWeekView } from './CalendarWeekView'

export function CalendarPage() {
  const timezone = useSessionStore((state) => state.timezone)
  const [now, setNow] = useState(() => new Date())
  const [params] = useSearchParams()
  const location = useLocation()
  const navigateTo = useNavigate()
  const today = localDate(now, timezone)
  const requestedDate = params.get('date')
  const requestedView = params.get('view')
  const date = validCalendarDate(requestedDate) ? requestedDate : today
  const view: CalendarView =
    CALENDAR_VIEWS.find((item) => item.value === requestedView)?.value ?? 'week'
  const label = calendarPeriodLabel(date, view)
  const dates = calendarDates(date, view)
  const previous = shiftCalendarDate(date, view, -1)
  const next = shiftCalendarDate(date, view, 1)
  const previousLabel =
    view === 'day' ? 'Предыдущий день' : view === 'week' ? 'Предыдущая неделя' : 'Предыдущий месяц'
  const nextLabel =
    view === 'day' ? 'Следующий день' : view === 'week' ? 'Следующая неделя' : 'Следующий месяц'

  useEffect(() => {
    const update = () => setNow(new Date())
    const timer = window.setInterval(update, 30_000)
    window.addEventListener('focus', update)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('focus', update)
    }
  }, [])

  useEffect(() => {
    if (requestedDate === date && requestedView === view) return
    const updated = new URLSearchParams(params)
    updated.set('date', date)
    updated.set('view', view)
    navigateTo({ search: updated.toString(), hash: location.hash }, { replace: true })
  }, [date, view, requestedDate, requestedView, params, navigateTo, location.hash])

  const navigate = (selectedDate: string, selectedView = view) => {
    if (selectedDate === date && selectedView === view) return
    const updated = new URLSearchParams(params)
    updated.set('date', selectedDate)
    updated.set('view', selectedView)
    navigateTo({ search: updated.toString(), hash: location.hash })
  }

  return (
    <div className={styles.page}>
      <title>Календарь · Идеальный день</title>
      <PageHeader title="Календарь">
        <Segment.Root
          aria-label="Режим календаря"
          value={view}
          onValueChange={(value) => navigate(date, value as CalendarView)}
        >
          {CALENDAR_VIEWS.map((item) => (
            <Segment.Item key={item.value} value={item.value}>
              {item.label}
            </Segment.Item>
          ))}
        </Segment.Root>
      </PageHeader>
      <section className={styles.calendar} aria-labelledby="calendar-period">
        <div className={styles.toolbar}>
          <div className={styles.period}>
            <div className={styles.arrows}>
              <Button
                variant="secondary"
                className={styles.arrow}
                aria-label={previousLabel}
                disabled={previous === date}
                onClick={() => navigate(previous)}
              >
                <ChevronLeftIcon size={18} />
              </Button>
              <Button
                variant="secondary"
                className={styles.arrow}
                aria-label={nextLabel}
                disabled={next === date}
                onClick={() => navigate(next)}
              >
                <ChevronRightIcon size={18} />
              </Button>
            </div>
            <h2
              id="calendar-period"
              className={styles.periodLabel}
              aria-live="polite"
              aria-atomic="true"
            >
              {label}
            </h2>
          </div>
          <div className={styles.dateActions}>
            <Button variant="secondary" onClick={() => navigate(localDate(new Date(), timezone))}>
              Сегодня
            </Button>
            <label className={styles.datePicker}>
              <span className="visually-hidden">Выбрать дату</span>
              <input
                type="date"
                min={MIN_CALENDAR_DATE}
                max={MAX_CALENDAR_DATE}
                value={date}
                onChange={(event) => {
                  if (validCalendarDate(event.target.value)) navigate(event.target.value)
                }}
              />
            </label>
          </div>
        </div>
        {view === 'day' ? (
          <CalendarDayView key={date} date={date} now={now} />
        ) : view === 'week' ? (
          <CalendarWeekView
            key={dates[0]}
            dates={dates}
            selectedDate={date}
            today={today}
            onDaySelect={(day) => navigate(day, 'day')}
          />
        ) : (
          <ul className={styles.dates} data-view={view} aria-label="Даты выбранного периода">
            {dates.map((day) => (
              <li key={day}>
                <button
                  type="button"
                  className={styles.day}
                  aria-label={calendarDateLabel(day, {
                    weekday: 'long',
                    day: 'numeric',
                    month: 'long',
                    year: 'numeric',
                  })}
                  aria-current={day === today ? 'date' : undefined}
                  aria-pressed={day === date}
                  data-outside={
                    (view === 'month' && day.slice(0, 7) !== date.slice(0, 7)) || undefined
                  }
                  onClick={() => navigate(day)}
                >
                  <span className={styles.weekday}>
                    {calendarDateLabel(day, { weekday: 'short' })}
                  </span>
                  <span className={styles.dayNumber}>{Number(day.slice(8))}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
        <p className={styles.timezone}>Часовой пояс профиля: {timezone}</p>
      </section>
    </div>
  )
}
