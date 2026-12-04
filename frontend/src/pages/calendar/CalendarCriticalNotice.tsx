import { Link } from 'react-router'
import { paths } from '@/app/router/paths'
import { ChevronRightIcon } from '@/shared/ui/icon/icons'
import { Button } from '@/shared/ui/button/Button'
import { calendarCriticalLabel, useCalendarCriticalDays } from './useCalendarCriticalDays'
import styles from './CalendarCriticalNotice.module.css'

export function CalendarCriticalNotice({ date }: { date: string }) {
  const state = useCalendarCriticalDays(date, date)
  if (!state.enabled) return null
  if (state.isPending || state.isFetching)
    return (
      <p className={styles.feedback} role="status">
        Проверяем отметки у нуля…
      </p>
    )
  if (state.isError)
    return (
      <div className={styles.feedback} role="status">
        <p>Не удалось проверить отметки у нуля.</p>
        <Button variant="ghost" size="s" onClick={() => void state.refetch()}>
          Повторить проверку
        </Button>
      </div>
    )
  const day = state.data?.days.find((day) => day.date === date)
  if (!day) return null
  return (
    <Link className={styles.notice} to={`${paths.biorhythms}?period=week&date=${date}`}>
      <span>{calendarCriticalLabel(day)}</span>
      <ChevronRightIcon size={18} />
    </Link>
  )
}
