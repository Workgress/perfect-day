import { useEffect, useId, useState } from 'react'
import { ImportedEventCard } from './ImportedEventCard'
import type { DailySchedule } from '@/shared/model/schedule'
import { TASK_TYPES, type Task } from '@/shared/model/task'
import { Button } from '@/shared/ui/button/Button'
import {
  AlertTriangleIcon,
  CalendarIcon,
  CheckIcon,
  ClockIcon,
  ChevronDownIcon,
  CoffeeIcon,
  GripVerticalIcon,
  LinkIcon,
  LockIcon,
  MoonIcon,
  PlusIcon,
  SparklesIcon,
} from '@/shared/ui/icon/icons'
import { buildTimeline, SYSTEM_SLOT_LABELS, timelineClock, timelineDuration } from './timelineModel'
import styles from './DailyTimeline.module.css'
import { useTimelineDrag, type TimelineMove } from './useTimelineDrag'
import { TIMELINE_PIXELS_PER_MINUTE } from './timelineModel'
import type { CalendarInterval } from '@/shared/model/calendar'

type DailyTimelineProps = {
  day: DailySchedule
  now?: Date
  onTaskSelect?: (task: Task) => void
  selectedTaskId?: string | null
  onCreateTask?: (date: string, preferredStart?: string) => void
  onImportCalendar?: () => void
  onTaskMove?: TimelineMove
  movesDisabled?: boolean
  isTaskMoveBlocked?: (task: Task) => boolean
  variant?: 'today' | 'calendar'
  freeWindows?: CalendarInterval[]
}

function taskCount(count: number) {
  const plural = new Intl.PluralRules('ru-RU').select(count)
  return `${count} ${plural === 'one' ? 'задача' : plural === 'few' ? 'задачи' : 'задач'}`
}

function useTimelineClock(fixed?: Date) {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    if (fixed) return
    const update = () => setNow(new Date())
    const interval = window.setInterval(update, 30_000)
    window.addEventListener('focus', update)
    return () => {
      window.clearInterval(interval)
      window.removeEventListener('focus', update)
    }
  }, [fixed])
  return fixed ?? now
}

export function DailyTimeline(props: DailyTimelineProps) {
  return <TimelineContent key={`${props.day.date}:${props.day.timezone}`} {...props} />
}

function TimelineContent({
  day,
  now: fixedNow,
  onTaskSelect,
  selectedTaskId,
  onCreateTask,
  onImportCalendar,
  onTaskMove,
  movesDisabled,
  isTaskMoveBlocked,
  variant = 'today',
  freeWindows,
}: DailyTimelineProps) {
  const calendar = variant === 'calendar'
  const now = useTimelineClock(fixedNow)
  const [showCompleted, setShowCompleted] = useState(false)
  const id = useId()
  const { scaleRef, drag, drop, announcement, canMove, ...movement } = useTimelineDrag({
    day,
    now,
    onMove: onTaskMove,
    disabled: movesDisabled,
    isBlocked: isTaskMoveBlocked,
  })
  let timeline: ReturnType<typeof buildTimeline>
  try {
    timeline = buildTimeline(day, calendar || showCompleted, now)
    if (!calendar && !day.tasks.length && !day.slots.some((slot) => slot.kind === 'history'))
      timeline = buildTimeline({ ...day, slots: [] }, showCompleted, now)
  } catch (error) {
    return (
      <section className={styles.error} role="alert">
        <AlertTriangleIcon size={20} />
        <div>
          <h2 className="text-heading">Не удалось показать план дня</h2>
          <p>{error instanceof Error ? error.message : 'Проверьте данные расписания.'}</p>
        </div>
      </section>
    )
  }
  const clock = (at: number) => timelineClock(at, day.timezone)
  const range = (start: number, end: number) => `${clock(start)}–${clock(end)}`
  const taskIds = new Set(
    day.slots.filter((slot) => slot.kind === 'task').map((slot) => slot.task_id),
  )
  const completedCount = day.tasks.filter((task) => task.status === 'done').length
  const completedPlural = new Intl.PluralRules('ru-RU').select(completedCount)
  const completedLabel = `${taskCount(completedCount)} ${completedPlural === 'one' ? 'выполнена' : completedPlural === 'few' ? 'выполнены' : 'выполнено'}`
  const empty =
    !day.external_events?.length &&
    ((!day.tasks.length && !day.slots.some((slot) => slot.kind === 'history')) ||
      day.slots.length === 0)
  const withoutSlots = day.tasks.filter((task) => !taskIds.has(task.id))
  const unplaced = withoutSlots.filter(
    (task) => task.status !== 'done' && task.status !== 'skipped',
  )
  const finished = withoutSlots.filter(
    (task) => task.status === 'done' || task.status === 'skipped',
  )
  const firstCompleted = timeline.completed[0]
  const lastCompleted = timeline.completed.at(-1)
  const collapsedTaskIds = new Set(timeline.completed.map(({ task }) => task?.id))
  const otherCompleted = day.tasks.filter(
    (task) => task.status === 'done' && !collapsedTaskIds.has(task.id),
  )
  const openTask = (task: Task) => onTaskSelect?.(task)

  return (
    <section className={styles.timeline} aria-labelledby={`${id}-heading`}>
      <header className={styles.header}>
        <div>
          <h2 id={`${id}-heading`} className="text-heading">
            План на день
          </h2>
          <p className={styles.subtitle}>
            {taskCount(day.tasks.length)}
            {!!day.external_events?.length && ' · Из календаря: ' + day.external_events.length}
            {day.tasks.length
              ? ` · ${timelineDuration(timeline.scheduledMinutes)} запланировано`
              : ''}
          </p>
        </div>
        {day.tasks.length ? (
          <div className={styles.legend} aria-label="Обозначения на шкале">
            <span>
              <SparklesIcon size={14} /> поставлено алгоритмом
            </span>
            <span>
              <LockIcon size={14} /> закреплено
            </span>
            <span>
              <span className={styles.cycleKey} aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
              окна по циклам
            </span>
          </div>
        ) : null}
        {!!day.external_events?.length && onImportCalendar && (
          <Button variant="ghost" size="s" onClick={onImportCalendar}>
            <LinkIcon size={16} />
            Импортировать из календаря
          </Button>
        )}
      </header>
      {timeline.separateEvents.map((event) => (
        <ImportedEventCard key={event.id} event={event} timezone={day.timezone} date={day.date} />
      ))}
      {calendar || !day.tasks.length ? null : completedCount > 0 ? (
        <button
          className={styles.completed}
          type="button"
          aria-expanded={showCompleted}
          aria-controls={`${id}-scale ${id}-completed`}
          onClick={() => setShowCompleted((current) => !current)}
        >
          <CheckIcon size={16} />
          <span>
            {completedLabel}
            {firstCompleted && lastCompleted && timeline.completed.length === completedCount
              ? ` · ${range(firstCompleted.start, lastCompleted.end)}`
              : ''}
          </span>
          <span className={styles.completedAction}>
            {showCompleted ? 'Скрыть' : 'Показать'} <ChevronDownIcon size={14} />
          </span>
        </button>
      ) : (
        <div className={styles.completed}>
          <CheckIcon size={16} />
          <span>{completedLabel}</span>
        </div>
      )}
      {!calendar && completedCount > 0 ? (
        <ul
          id={`${id}-completed`}
          className={styles.completedList}
          hidden={!showCompleted}
          aria-label="Выполненные задачи"
        >
          {otherCompleted.map((task) => (
            <li key={task.id}>
              <CheckIcon size={14} />
              {onTaskSelect ? (
                <button
                  type="button"
                  onClick={() => openTask(task)}
                  aria-haspopup="dialog"
                  data-task-details-trigger
                >
                  {task.title}
                </button>
              ) : (
                <span>{task.title}</span>
              )}
            </li>
          ))}
        </ul>
      ) : null}
      {onTaskMove ? (
        <p
          id={`${id}-drag-help`}
          className={drag?.active && drop ? styles.dragHelp : 'visually-hidden'}
          role="status"
          aria-live="polite"
        >
          {drag?.active && drop
            ? `${range(drop.start, drop.start + drag.task.duration_min * 60_000)}. ${drop.error ?? 'Отпустите или нажмите Enter, чтобы перенести задачу.'}`
            : announcement}
        </p>
      ) : null}
      {onTaskMove ? (
        <p id={`${id}-drag-keys`} className="visually-hidden">
          На ручке нажмите пробел или Enter, измените время стрелками вверх и вниз, затем нажмите
          Enter для сохранения. Shift со стрелкой — 15 минут. Escape — отмена.
        </p>
      ) : null}
      <div
        ref={scaleRef}
        onClickCapture={(event) => movement.onClickCapture(event)}
        id={`${id}-scale`}
        className={styles.scale}
        style={{ height: timeline.height + 24 }}
      >
        {timeline.rows.length || timeline.events.length ? (
          <div className={styles.rail} aria-hidden="true" style={{ height: timeline.height }}>
            {timeline.events.map(({ id, top, intervalHeight: height }) => (
              <span
                key={id}
                className={styles.railSegment}
                data-type="routine"
                style={{ top, height }}
              />
            ))}
            {timeline.rows.map(({ slot, task, top, height }) => (
              <span
                key={slot.id}
                className={styles.railSegment}
                data-type={task?.type ?? (slot.kind === 'lunch' ? 'routine' : 'rest')}
                style={{ top, height }}
              />
            ))}
          </div>
        ) : null}
        {timeline.ticks.map((tick) => (
          <div key={tick.at} className={styles.tick} style={{ top: tick.top }} aria-hidden="true">
            <span
              style={{
                visibility:
                  timeline.now && Math.abs(tick.top - timeline.now.top) < 20 ? 'hidden' : undefined,
              }}
            >
              {tick.label}
              {tick.offset ? <small>{tick.offset}</small> : null}
            </span>
            <span />
          </div>
        ))}
        {timeline.start < timeline.workStart ? (
          <div
            className={styles.outside}
            style={{ top: 0, height: timeline.position(timeline.workStart) }}
          >
            {timeline.position(timeline.workStart) >= 32
              ? `До рабочего окна · ${clock(timeline.workStart)}`
              : null}
          </div>
        ) : null}
        {timeline.end > timeline.workEnd ? (
          <div
            className={styles.outside}
            style={{
              top: timeline.position(timeline.workEnd),
              height: timeline.position(timeline.end) - timeline.position(timeline.workEnd),
            }}
          >
            {timeline.position(timeline.end) - timeline.position(timeline.workEnd) >= 32
              ? `Вне рабочего окна · после ${clock(timeline.workEnd)}`
              : null}
          </div>
        ) : null}
        {calendar || !empty
          ? (freeWindows
              ? freeWindows.map((window) => ({
                  start: Date.parse(window.start_at),
                  end: Date.parse(window.end_at),
                }))
              : timeline.gaps
            ).map((gap) => {
              const label = `Свободно ${range(gap.start, gap.end)} · ${timelineDuration((gap.end - gap.start) / 60_000)}`
              const content = (
                <>
                  {calendar ? <ClockIcon size={16} /> : <PlusIcon size={16} />}
                  <span>{label}</span>
                </>
              )
              const height = timeline.position(gap.end) - timeline.position(gap.start)
              const inset = Math.min(2, height / 4)
              const style = {
                top: timeline.position(gap.start) + inset,
                height: height - inset * 2,
              }
              const short = style.height < 28
              return onCreateTask ? (
                <button
                  key={gap.start}
                  type="button"
                  className={styles.free}
                  style={style}
                  aria-label={`Добавить задачу: ${label}`}
                  data-size={short ? 'tiny' : style.height < 44 ? 'compact' : undefined}
                  title={label}
                  onClick={() => onCreateTask(day.date, clock(gap.start))}
                >
                  {content}
                </button>
              ) : (
                <div
                  key={gap.start}
                  className={styles.free}
                  style={style}
                  role="note"
                  aria-label={label}
                  data-size={short ? 'tiny' : style.height < 44 ? 'compact' : undefined}
                  title={label}
                >
                  {content}
                </div>
              )
            })
          : null}
        <ol className={styles.slots} aria-label="Интервалы расписания">
          {timeline.events.map((event) => (
            <ImportedEventCard
              key={event.id}
              event={event}
              timezone={day.timezone}
              date={day.date}
              placement={{ top: event.top, height: event.height }}
            />
          ))}
          {timeline.rows.map(({ slot, task, start, end, duration, top, height }) => {
            const movable = task && canMove(task)
            const dragging = drag?.active && drag.slotId === slot.id
            const shownStart = dragging ? drop!.start : start
            const shownEnd = dragging ? shownStart + task!.duration_min * 60_000 : end
            const label = task
              ? task.title
              : SYSTEM_SLOT_LABELS[slot.kind as keyof typeof SYSTEM_SLOT_LABELS]
            const type = task?.type ?? (slot.kind === 'lunch' ? 'routine' : 'rest')
            const state =
              task?.status === 'done'
                ? 'Выполнена'
                : task?.status === 'skipped'
                  ? 'Пропущена'
                  : slot.is_pinned
                    ? 'Время закреплено'
                    : 'Поставлена алгоритмом'
            const accessible = `${label}. ${range(start, end)}. ${timelineDuration(duration)}. ${task ? `${TASK_TYPES[task.type]}. ${state}.` : slot.kind === 'history' ? 'Прошедший интервал сохранён в истории дня.' : 'Системный интервал.'}`
            const Marker = task
              ? task.status === 'done'
                ? CheckIcon
                : slot.is_pinned
                  ? LockIcon
                  : SparklesIcon
              : slot.kind === 'history'
                ? ClockIcon
                : slot.kind === 'rest'
                  ? MoonIcon
                  : slot.kind === 'lunch'
                    ? PlusIcon
                    : CoffeeIcon
            const content = (
              <>
                <div className={styles.cardContent}>
                  <span className={styles.cardTitle}>{label}</span>
                  <span className={styles.cardMeta}>
                    {range(shownStart, shownEnd)} ·{' '}
                    {timelineDuration(dragging ? task!.duration_min : duration)}
                    <span className={styles.cardType}>
                      {' '}
                      ·{' '}
                      {task
                        ? TASK_TYPES[task.type].toLowerCase()
                        : slot.kind === 'lunch'
                          ? 'рутина'
                          : slot.kind === 'history'
                            ? 'история дня'
                            : 'отдых'}
                    </span>
                  </span>
                </div>
                {slot.kind !== 'lunch' ? <Marker size={14} /> : null}
                {!calendar &&
                !onTaskMove &&
                task &&
                task.status !== 'done' &&
                task.status !== 'skipped' ? (
                  <span className={styles.dragHint} aria-hidden="true">
                    <GripVerticalIcon size={16} />
                  </span>
                ) : null}
              </>
            )
            return (
              <li
                key={slot.id}
                className={styles.slot}
                style={{
                  top: dragging ? timeline.position(drop!.start) : top,
                  height: dragging ? drag!.task.duration_min * TIMELINE_PIXELS_PER_MINUTE : height,
                }}
                data-movable={movable || undefined}
                data-dragging={dragging || undefined}
                data-drag-peer={
                  (!!drag?.active && task?.id === drag.task.id && !dragging) || undefined
                }
                data-drop-invalid={(dragging && !!drop?.error) || undefined}
                data-slot-id={slot.id}
                data-kind={slot.kind}
                data-type={type}
                data-status={task?.status}
                data-selected={(task && task.id === selectedTaskId) || undefined}
                data-size={
                  duration < 15
                    ? 'tiny'
                    : duration < 40
                      ? 'compact'
                      : duration < 80
                        ? 'regular'
                        : 'long'
                }
              >
                {task && onTaskSelect ? (
                  <button
                    type="button"
                    className={styles.card}
                    aria-label={accessible}
                    title={accessible}
                    data-task-edit-trigger
                    data-task-details-trigger
                    data-calendar-task={calendar ? task.id : undefined}
                    aria-haspopup="dialog"
                    aria-expanded={task.id === selectedTaskId}
                    onClick={() => openTask(task)}
                    onPointerDown={(event) =>
                      movement.pointerDown(event, task, slot.id, start, timeline.start)
                    }
                    onDragStart={(event) => event.preventDefault()}
                    onLostPointerCapture={(event) => movement.lostPointerCapture(event.pointerId)}
                  >
                    {content}
                  </button>
                ) : (
                  <article className={styles.card} aria-label={accessible} title={accessible}>
                    {content}
                  </article>
                )}
                {movable ? (
                  <button
                    type="button"
                    className={styles.dragHandle}
                    aria-label={`Перетащить задачу «${task.title}»`}
                    aria-describedby={`${id}-drag-help ${id}-drag-keys`}
                    aria-pressed={!!dragging}
                    data-timeline-drag-task={task.id}
                    onPointerDown={(event) =>
                      movement.pointerDown(event, task, slot.id, start, timeline.start, true)
                    }
                    onKeyDown={(event) =>
                      movement.keyDown(event, task, slot.id, start, timeline.start)
                    }
                    onClick={(event) => event.preventDefault()}
                    onBlur={movement.blurHandle}
                    onLostPointerCapture={(event) => movement.lostPointerCapture(event.pointerId)}
                  >
                    <GripVerticalIcon size={16} />
                  </button>
                ) : null}
              </li>
            )
          })}
        </ol>
        {empty && !calendar ? (
          <div
            className={styles.empty}
            role="status"
            style={
              timeline.now && timeline.now.top < timeline.height - 400
                ? { top: Math.max(96, timeline.now.top + 38) }
                : undefined
            }
          >
            <CalendarIcon size={24} />
            <h3 className="text-heading">
              {unplaced.length
                ? 'Задачи пока не распределены'
                : finished.length
                  ? 'Нет запланированных интервалов'
                  : 'На сегодня задач нет'}
            </h3>
            <p>
              {unplaced.length
                ? 'Задачи без времени — под расписанием. Откройте задачу, чтобы увидеть причину и изменить параметры.'
                : finished.length
                  ? 'Выполненные и пропущенные задачи доступны через поиск.'
                  : 'Добавьте задачу — подберём для неё подходящее время в течение дня.'}
            </p>
            {onCreateTask ? (
              <Button className={styles.emptyAction} onClick={() => onCreateTask(day.date)}>
                <PlusIcon size={18} />
                Добавить задачу
              </Button>
            ) : null}
            <Button
              className={styles.emptyAction}
              variant="ghost"
              onClick={onImportCalendar}
              disabled={!onImportCalendar}
            >
              <LinkIcon size={18} />
              Импортировать из календаря
            </Button>
          </div>
        ) : null}
        {timeline.now ? (
          <div
            className={styles.now}
            style={{ top: timeline.now.top }}
            aria-label={`Сейчас ${timeline.now.label}`}
          >
            <span>{timeline.now.label}</span>
            <span />
          </div>
        ) : null}
      </div>
    </section>
  )
}
