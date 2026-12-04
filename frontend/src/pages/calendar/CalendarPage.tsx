import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Outlet, useLocation, useMatch, useNavigate, useSearchParams } from 'react-router'
import { calendarTaskPath, paths } from '@/app/router/paths'
import type { Task } from '@/shared/model/task'
import { localDate } from '@/shared/lib/dateTime'
import { useSessionStore } from '@/stores/session'
import {
  CALENDAR_VIEWS,
  calendarDates,
  calendarDateLabel,
  validCalendarDate,
  type CalendarView,
} from './calendarNavigation'
import styles from './CalendarPage.module.css'
import { CalendarDayView } from './CalendarDayView'
import { CalendarWeekView } from './CalendarWeekView'
import { CalendarMonthView } from './CalendarMonthView'
import { CalendarHeader } from './CalendarHeader'
import { calendarWeekNumber, calendarWeekTitle, decimalHours } from './calendarWeekModel'

export function CalendarPage() {
  const timezone = useSessionStore((state) => state.timezone)
  const [now, setNow] = useState(() => new Date())
  const [params] = useSearchParams()
  const location = useLocation()
  const navigateTo = useNavigate()
  const pageRef = useRef<HTMLDivElement>(null)
  const restoreModeFocus = useRef(false)
  const generation = useSessionStore((state) => state.generation)
  const selectedTaskId = useMatch(`${paths.calendarTaskDetails}/*`)?.params.taskId
  const openTask = (task: Task) =>
    navigateTo(
      { pathname: calendarTaskPath(task.id), search: location.search, hash: location.hash },
      {
        state: {
          calendarTaskOrigin: {
            generation,
            returnTo: `${paths.calendar}${location.search}${location.hash}`,
          },
        },
      },
    )
  const today = localDate(now, timezone)
  const requestedDate = params.get('date')
  const requestedView = params.get('view')
  const date = validCalendarDate(requestedDate) ? requestedDate : today
  const view: CalendarView =
    CALENDAR_VIEWS.find((item) => item.value === requestedView)?.value ?? 'week'
  const dates = calendarDates(date, view)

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
  const changeView = (value: string) => {
    restoreModeFocus.current = document.activeElement?.getAttribute('role') === 'radio'
    navigate(date, value as CalendarView)
  }
  useLayoutEffect(() => {
    if (!restoreModeFocus.current) return
    restoreModeFocus.current = false
    pageRef.current?.querySelector<HTMLElement>('[role="radio"][aria-checked="true"]')?.focus()
  }, [view])
  const header = (plannedMinutes?: number) => (
    <CalendarHeader
      date={date}
      view={view}
      title={
        view === 'week'
          ? calendarWeekTitle(dates, date)
          : view === 'day'
            ? calendarDateLabel(date, { day: 'numeric', month: 'long' })
            : `${calendarDateLabel(date, { month: 'long' })} ${Number(date.slice(0, 4))}`
      }
      eyebrow={
        view === 'week'
          ? `${calendarDateLabel(date, { month: 'long' })} ${Number(date.slice(0, 4))} · ${calendarWeekNumber(date)}-я неделя${plannedMinutes === undefined ? '' : ` · ${decimalHours(plannedMinutes)} в плане`}`
          : 'Календарь'
      }
      onDateChange={(day) => navigate(day)}
      onViewChange={changeView}
      onToday={() => navigate(localDate(new Date(), timezone))}
      onAddTask={() => navigateTo(paths.newTask)}
    />
  )

  return (
    <div ref={pageRef} className={styles.page} data-view={view}>
      <title>Календарь · Идеальный день</title>
      {view !== 'week' ? header() : null}
      <section className={styles.calendar} aria-labelledby="calendar-period">
        {view === 'day' ? (
          <CalendarDayView
            key={date}
            date={date}
            now={now}
            onTaskSelect={openTask}
            selectedTaskId={selectedTaskId}
            onToday={() => navigate(localDate(new Date(), timezone))}
          />
        ) : view === 'week' ? (
          <CalendarWeekView
            key={dates[0]}
            dates={dates}
            selectedDate={date}
            today={today}
            onDaySelect={(day) => navigate(day, 'day')}
            onTaskSelect={openTask}
            selectedTaskId={selectedTaskId}
            now={now}
            renderHeader={header}
          />
        ) : (
          <CalendarMonthView
            key={date.slice(0, 7)}
            dates={dates}
            selectedDate={date}
            today={today}
            onDaySelect={(day) => navigate(day, 'day')}
          />
        )}
      </section>
      <Outlet />
    </div>
  )
}
