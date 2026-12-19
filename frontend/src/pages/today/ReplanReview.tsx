import type { SavedSchedule } from '@/shared/model/schedule'
import { TASK_TYPES, type Task } from '@/shared/model/task'
import { Button } from '@/shared/ui/button/Button'
import {
  AlertTriangleIcon,
  ArrowRightIcon,
  CheckIcon,
  LockIcon,
  PlusIcon,
  RefreshIcon,
  SparklesIcon,
  XIcon,
} from '@/shared/ui/icon/icons'
import { resolveLocalDateTime } from '@/shared/lib/dateTime'
import { plannerExplanation } from '@/shared/lib/plannerText'
import { ActionConfirmation } from './ActionConfirmation'
import { taskTimeLabel } from './taskTimeOptions'
import { timelineClock, timelineDuration } from './timelineModel'
import styles from './ReplanReview.module.css'

type Interval = { start_at: string; end_at: string }

function intervals(schedule?: SavedSchedule) {
  const result = new Map<string, Interval[]>()
  for (const slot of schedule?.slots ?? []) {
    if (slot.kind !== 'task') continue
    const list = result.get(slot.task_id) ?? []
    list.push({ start_at: slot.start_at, end_at: slot.end_at })
    result.set(slot.task_id, list)
  }
  for (const list of result.values())
    list.sort((a, b) => Date.parse(a.start_at) - Date.parse(b.start_at))
  return result
}

export function scheduleChanges(before: SavedSchedule | undefined, after: SavedSchedule) {
  const old = intervals(before),
    next = intervals(after)
  return [...new Set([...old.keys(), ...next.keys()])].flatMap((id) => {
    const a = old.get(id) ?? [],
      b = next.get(id) ?? []
    const same =
      a.length === b.length &&
      a.every(
        (value, i) =>
          Date.parse(value.start_at) === Date.parse(b[i].start_at) &&
          Date.parse(value.end_at) === Date.parse(b[i].end_at),
      )
    return same ? [] : [{ id, before: a, after: b }]
  })
}

function ReviewTimeline({
  title,
  schedule,
  tasks,
  start,
  end,
  timezone,
  changedIds,
}: {
  title: string
  schedule?: SavedSchedule
  tasks: Map<string, Task>
  start: number
  end: number
  timezone: string
  changedIds?: Set<string>
}) {
  const slots = schedule?.slots.filter((slot) => slot.kind === 'task') ?? []
  const ticks = Array.from({ length: 5 }, (_, i) =>
    timelineClock(start + ((end - start) * i) / 4, timezone),
  )
  return (
    <figure className={styles.timeline}>
      <figcaption>{title}</figcaption>
      <div className={styles.track}>
        {slots.map((slot) => {
          if (slot.kind !== 'task') return null
          const task = tasks.get(slot.task_id)
          const left = ((Date.parse(slot.start_at) - start) / (end - start)) * 100
          const width =
            ((Date.parse(slot.end_at) - Date.parse(slot.start_at)) / (end - start)) * 100
          return (
            <span
              key={slot.id}
              className={styles.bar}
              data-type={task?.type ?? 'routine'}
              data-changed={changedIds?.has(slot.task_id) || undefined}
              style={{ left: `${left}%`, width: `${width}%` }}
              title={`${task?.title ?? 'Задача'} · ${timelineClock(Date.parse(slot.start_at), timezone)}–${timelineClock(Date.parse(slot.end_at), timezone)}`}
            >
              {task?.title ?? 'Задача'}
            </span>
          )
        })}
      </div>
      <div className={styles.ticks} aria-hidden="true">
        {ticks.map((tick, index) => (
          <span key={index}>{tick}</span>
        ))}
      </div>
    </figure>
  )
}

export function ReplanReview({
  review,
  tasks,
  now,
  workStart = '08:00',
  workEnd = '18:00',
  onClose,
}: {
  review: { before?: SavedSchedule; after: SavedSchedule }
  tasks: Task[]
  now: Date
  workStart?: string
  workEnd?: string
  onClose: () => void
}) {
  const changes = scheduleChanges(review.before, review.after)
  const tasksById = new Map(tasks.map((task) => [task.id, task]))
  const changedIds = new Set(changes.map((change) => change.id))
  const before = intervals(review.before)
  const after = intervals(review.after)
  const unchanged = [
    ...new Set([
      ...before.keys(),
      ...after.keys(),
      ...review.after.unscheduled.map((task) => task.task_id),
    ]),
  ]
    .filter((id) => !changedIds.has(id))
    .map((id) => ({ id, before: before.get(id) ?? [], after: after.get(id) ?? [] }))
  const added = changes.filter((change) => !change.before.length).length
  const removed = changes.filter((change) => !change.after.length).length
  const moved = changes.length - added - removed
  const overloaded = review.after.metrics.planned_min > review.after.metrics.capacity_min
  const timezone = review.after.timezone
  const date = review.after.planned_date
  const workOpen = resolveLocalDateTime(`${date}T${workStart.slice(0, 5)}`, timezone)
  const workClose = resolveLocalDateTime(`${date}T${workEnd.slice(0, 5)}`, timezone)
  const bounds = [review.before, review.after].flatMap((schedule) =>
    (schedule?.slots ?? []).filter((slot) => slot.kind === 'task'),
  )
  const start = Math.min(
    workOpen.status === 'valid' ? workOpen.instant : Date.parse(`${date}T00:00:00Z`),
    ...bounds.map((slot) => Date.parse(slot.start_at)),
  )
  const end = Math.max(
    start + 60_000,
    workClose.status === 'valid' ? workClose.instant : start + 10 * 3600_000,
    ...bounds.map((slot) => Date.parse(slot.end_at)),
  )
  const label = (list: Interval[]) =>
    list.length
      ? list
          .map((slot) => taskTimeLabel(slot.start_at, slot.end_at, review.after.timezone, now))
          .join(', ')
      : 'Без времени'
  return (
    <ActionConfirmation
      title="Результат перепланирования"
      wide
      onClose={onClose}
      headerIcon={<RefreshIcon size={20} />}
      returnFocusSelector="[data-replan-trigger]"
    >
      <p className={styles.summary}>
        Размещено: {added} · Перенесено: {moved} · Без изменений: {unchanged.length}
        {removed ? ` · Без времени: ${removed}` : ''}
      </p>
      {!changes.length ? <p className={styles.summary}>Время задач не изменилось.</p> : null}
      {changes.length || unchanged.length ? (
        <ul className={styles.entries}>
          {[...changes, ...unchanged].map((change) => {
            const task = tasksById.get(change.id)
            const isChanged = changedIds.has(change.id)
            const pinned =
              !!task?.is_pinned ||
              review.after.slots.some((slot) => slot.task_id === change.id && slot.is_pinned)
            const status = !isChanged
              ? 'same'
              : !change.before.length
                ? 'added'
                : !change.after.length
                  ? 'removed'
                  : 'moved'
            const Marker =
              status === 'added'
                ? PlusIcon
                : status === 'moved'
                  ? ArrowRightIcon
                  : status === 'removed'
                    ? XIcon
                    : pinned
                      ? LockIcon
                      : CheckIcon
            const explanation = review.after.slots.find(
              (slot) => slot.task_id === change.id,
            )?.explanation
            return (
              <li key={change.id} className={styles.entry} data-status={status}>
                <span className={styles.marker}>
                  <Marker size={17} />
                </span>
                <div className={styles.entryContent}>
                  <div className={styles.entryTitle}>
                    <strong>{task?.title ?? 'Задача'}</strong>
                    {task ? (
                      <span className={styles.type} data-type={task.type}>
                        {TASK_TYPES[task.type]}
                      </span>
                    ) : null}
                  </div>
                  <div className={styles.times}>
                    {status === 'added' ? <span className={styles.added}>Размещена</span> : null}
                    {status === 'moved' || status === 'removed' ? (
                      <>
                        <span className={styles.previous}>{label(change.before)}</span>
                        <ArrowRightIcon size={14} />
                      </>
                    ) : null}
                    <span>{label(change.after)}</span>
                  </div>
                  {status === 'same' ? (
                    <p className={styles.reason}>
                      {pinned ? <LockIcon size={14} /> : <CheckIcon size={14} />}
                      {pinned ? 'Закреплена — осталась на месте.' : 'Без изменений.'}
                    </p>
                  ) : explanation ? (
                    <p className={styles.reason}>
                      <SparklesIcon size={14} />
                      {plannerExplanation(explanation)}
                    </p>
                  ) : null}
                </div>
              </li>
            )
          })}
        </ul>
      ) : null}
      <div className={styles.comparison}>
        <ReviewTimeline
          title="Было"
          schedule={review.before}
          tasks={tasksById}
          start={start}
          end={end}
          timezone={timezone}
        />
        <ReviewTimeline
          title="Стало"
          schedule={review.after}
          tasks={tasksById}
          start={start}
          end={end}
          timezone={timezone}
          changedIds={changedIds}
        />
      </div>
      <div className={styles.load} data-overloaded={overloaded || undefined}>
        {overloaded ? <AlertTriangleIcon size={18} /> : <CheckIcon size={18} />}
        <p>
          Нагрузка:{' '}
          {review.before ? `${timelineDuration(review.before.metrics.planned_min)} → ` : ''}
          {timelineDuration(review.after.metrics.planned_min)} из{' '}
          {timelineDuration(review.after.metrics.capacity_min)}
        </p>
      </div>
      {review.after.unscheduled.length ? (
        <p className={styles.summary}>
          Без времени: {review.after.unscheduled.length}. Пояснения доступны в списке задач.
        </p>
      ) : null}
      <div className={styles.footer}>
        <span className={styles.saved}>Изменения уже сохранены.</span>
        <Button data-confirm-cancel onClick={onClose}>
          <CheckIcon size={18} /> К плану
        </Button>
      </div>
    </ActionConfirmation>
  )
}
