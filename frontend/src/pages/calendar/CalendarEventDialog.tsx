import { useId, type ReactNode } from 'react'
import { Button } from '@/shared/ui/button/Button'
import { useTaskDialog } from '@/pages/today/useTaskDialog'
import styles from './CalendarEventDialog.module.css'

export function CalendarEventDialog({
  title,
  taskId,
  onClose,
  children,
}: {
  title: string
  taskId: string
  onClose: () => void
  children: ReactNode
}) {
  const titleId = useId()
  const trigger = /^[\da-f-]{36}$/i.test(taskId)
    ? `[data-calendar-task="${taskId}"]`
    : '[data-calendar-task=""]'
  const { dialogRef, onKeyDown } = useTaskDialog(
    onClose,
    trigger,
    '[data-calendar-event-title]',
    '#calendar-period',
  )
  return (
    <dialog
      ref={dialogRef}
      className={styles.dialog}
      aria-modal="true"
      aria-labelledby={titleId}
      onKeyDown={onKeyDown}
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
      onClick={(event) => {
        if (event.currentTarget !== event.target) return
        const bounds = event.currentTarget.getBoundingClientRect()
        if (
          event.clientX < bounds.left ||
          event.clientX > bounds.right ||
          event.clientY < bounds.top ||
          event.clientY > bounds.bottom
        )
          onClose()
      }}
    >
      <div className={styles.content}>
        <h2 id={titleId} tabIndex={-1} data-calendar-event-title className={styles.title}>
          {title}
        </h2>
        {children}
        <Button className={styles.close} onClick={onClose}>
          Закрыть
        </Button>
      </div>
    </dialog>
  )
}
