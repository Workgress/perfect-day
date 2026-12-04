import { Button } from '@/shared/ui/button/Button'
import { ChevronLeftIcon, ChevronRightIcon, PlusIcon } from '@/shared/ui/icon/icons'
import * as Segment from '@/shared/ui/segment/Segment'
import {
  CALENDAR_VIEWS,
  MIN_CALENDAR_DATE,
  MAX_CALENDAR_DATE,
  validCalendarDate,
  shiftCalendarDate,
  type CalendarView,
} from './calendarNavigation'
import styles from './CalendarPage.module.css'

export function CalendarHeader({
  date,
  view,
  title,
  eyebrow,
  onDateChange,
  onViewChange,
  onToday,
  onAddTask,
}: {
  date: string
  view: CalendarView
  title: string
  eyebrow: string
  onDateChange: (date: string) => void
  onViewChange: (view: string) => void
  onToday: () => void
  onAddTask: () => void
}) {
  const previous = shiftCalendarDate(date, view, -1)
  const next = shiftCalendarDate(date, view, 1)
  return (
    <header className={styles.dayHeader}>
      <div className={styles.dayHeading}>
        <p className={styles.eyebrow}>{eyebrow}</p>
        <div className={styles.dayHeadingRow}>
          <div className={styles.dayDate}>
            <h1 id="calendar-period" tabIndex={-1} aria-live="polite" aria-atomic="true">
              {title}
            </h1>
            <label className={styles.dayDatePicker}>
              <span className="visually-hidden">Выбрать дату</span>
              <input
                type="date"
                min={MIN_CALENDAR_DATE}
                max={MAX_CALENDAR_DATE}
                value={date}
                onClick={(event) => event.currentTarget.showPicker?.()}
                onChange={(event) => {
                  if (validCalendarDate(event.target.value)) onDateChange(event.target.value)
                }}
              />
            </label>
          </div>
          <div className={styles.dayNavigation}>
            <Button
              variant="ghost"
              aria-label={
                view === 'day'
                  ? 'Предыдущий день'
                  : view === 'week'
                    ? 'Предыдущая неделя'
                    : 'Предыдущий месяц'
              }
              disabled={previous === date}
              onClick={() => onDateChange(previous)}
            >
              <ChevronLeftIcon size={18} />
            </Button>
            <Button variant="ghost" onClick={onToday}>
              Сегодня
            </Button>
            <Button
              variant="ghost"
              aria-label={
                view === 'day'
                  ? 'Следующий день'
                  : view === 'week'
                    ? 'Следующая неделя'
                    : 'Следующий месяц'
              }
              disabled={next === date}
              onClick={() => onDateChange(next)}
            >
              <ChevronRightIcon size={18} />
            </Button>
          </div>
        </div>
      </div>
      <div className={styles.dayActions}>
        <Segment.Root aria-label="Режим календаря" value={view} onValueChange={onViewChange}>
          {CALENDAR_VIEWS.map((item) => (
            <Segment.Item key={item.value} value={item.value}>
              {item.label}
            </Segment.Item>
          ))}
        </Segment.Root>
        <Button onClick={onAddTask}>
          <PlusIcon size={18} />
          Добавить задачу
        </Button>
      </div>
    </header>
  )
}
