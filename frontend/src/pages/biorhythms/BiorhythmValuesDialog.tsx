import { useId } from 'react'
import { createPortal } from 'react-dom'
import { useTaskDialog } from '@/pages/today/useTaskDialog'
import { Button } from '@/shared/ui/button/Button'
import { BIORHYTHM_CYCLES } from '@/shared/model/biorhythm'
import {
  CYCLE_ORDER,
  formatDate,
  formatPercent,
  type BiorhythmChartData,
} from './biorhythmChartModel'
import styles from './BiorhythmValuesDialog.module.css'

const COLUMN_LABELS = { physical: 'Физ.', emotional: 'Эмоц.', intellectual: 'Интелл.' }

export function BiorhythmValuesDialog({
  data,
  onClose,
  id,
}: {
  data: BiorhythmChartData
  onClose: () => void
  id: string
}) {
  const titleId = useId()
  const { dialogRef, onKeyDown } = useTaskDialog(
    onClose,
    '[data-biorhythm-values-trigger]',
    'button',
  )
  const days = data.points.filter(
    (point, index, points) => index === 0 || point.date !== points[index - 1].date,
  )
  const period =
    data.start.slice(0, 7) === data.end.slice(0, 7)
      ? formatDate(data.start, { month: 'long' })
      : `${formatDate(data.start, { day: 'numeric', month: 'short' })} — ${formatDate(data.end, { day: 'numeric', month: 'short' })}`

  return createPortal(
    <dialog
      id={id}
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
        if (event.target !== event.currentTarget) return
        const box = event.currentTarget.getBoundingClientRect()
        if (
          event.clientX < box.left ||
          event.clientX > box.right ||
          event.clientY < box.top ||
          event.clientY > box.bottom
        )
          onClose()
      }}
    >
      <div className={styles.content}>
        <h2 id={titleId} className={styles.title}>
          Значения за {period}
        </h2>
        <div
          className={styles.scroll}
          tabIndex={0}
          role="region"
          aria-label="Значения биоритмов по дням"
        >
          <table className={styles.table}>
            <caption className="visually-hidden">
              Биоритмы за выбранный период · {data.timezone}
            </caption>
            <thead>
              <tr>
                <th scope="col">Дата</th>
                {CYCLE_ORDER.map((cycle) => (
                  <th scope="col" key={cycle} aria-label={BIORHYTHM_CYCLES[cycle].label}>
                    {COLUMN_LABELS[cycle]}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {days.map((point) => (
                <tr key={point.date}>
                  <th scope="row">{formatDate(point.date, { day: 'numeric', month: 'short' })}</th>
                  {CYCLE_ORDER.map((cycle) => (
                    <td key={cycle}>{formatPercent(point.cycles[cycle].percent)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Button className={styles.close} onClick={onClose}>
          Закрыть
        </Button>
      </div>
    </dialog>,
    document.body,
  )
}
