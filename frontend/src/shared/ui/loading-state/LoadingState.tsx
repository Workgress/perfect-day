import { cx } from '@/shared/lib/cx'
import styles from './LoadingState.module.css'

export function LoadingState({
  label = 'Загружаем…',
  className,
}: {
  label?: string
  className?: string
}) {
  return (
    <div
      className={cx(styles.loading, className)}
      role="status"
      aria-live="polite"
      aria-busy="true"
    >
      <span className={styles.spinner} aria-hidden="true" />
      <p>{label}</p>
    </div>
  )
}
