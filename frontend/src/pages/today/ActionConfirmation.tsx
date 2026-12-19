import { useId, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useTaskDialog } from './useTaskDialog'
import { XIcon } from '@/shared/ui/icon/icons'
import styles from './ActionConfirmation.module.css'

export function ActionConfirmation({
  title,
  children,
  onClose,
  busy = false,
  wide = false,
  headerIcon,
  returnFocusSelector = '[data-task-details-trigger]',
}: {
  title: string
  children: ReactNode
  onClose: () => void
  busy?: boolean
  wide?: boolean
  headerIcon?: ReactNode
  returnFocusSelector?: string
}) {
  const id = useId()
  const close = () => {
    if (!busy) onClose()
  }
  const { dialogRef, onKeyDown } = useTaskDialog(
    close,
    returnFocusSelector,
    '[data-confirm-cancel]',
  )
  return createPortal(
    <dialog
      ref={dialogRef}
      className={styles.dialog}
      data-wide={wide || undefined}
      aria-modal="true"
      aria-labelledby={id}
      aria-busy={busy}
      onKeyDown={(event) => {
        event.stopPropagation()
        onKeyDown(event)
      }}
      onCancel={(event) => {
        event.preventDefault()
        event.stopPropagation()
        close()
      }}
      onClick={(event) => {
        event.stopPropagation()
        if (event.target !== event.currentTarget) return
        const box = event.currentTarget.getBoundingClientRect()
        if (
          event.clientX < box.left ||
          event.clientX > box.right ||
          event.clientY < box.top ||
          event.clientY > box.bottom
        )
          close()
      }}
    >
      {headerIcon ? (
        <header className={styles.iconHeading}>
          <span className={styles.headingIcon}>{headerIcon}</span>
          <h2 id={id}>{title}</h2>
          <button
            type="button"
            className={styles.close}
            aria-label="Закрыть"
            onClick={close}
            disabled={busy}
          >
            <XIcon size={18} />
          </button>
        </header>
      ) : (
        <h2 id={id}>{title}</h2>
      )}
      {children}
    </dialog>,
    document.body,
  )
}
