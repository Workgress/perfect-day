import {
  useEffect,
  useEffectEvent,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type PointerEvent,
} from 'react'
import type { DailySchedule } from '@/shared/model/schedule'
import type { Task } from '@/shared/model/task'
import { canDragTask, DRAG_STEP_MS, timelineDrop } from './timelineDragModel'
import { TIMELINE_PIXELS_PER_MINUTE } from './timelineModel'

export type TimelineMove = (task: Task, date: string, start: string) => Promise<boolean>
type Drag = {
  task: Task
  slotId: string
  original: number
  start: number
  timelineStart: number
  version: number | undefined
  active: boolean
  pointer?: { id: number; y: number; originY: number; offset: number; element: HTMLElement }
}

export function useTimelineDrag({
  day,
  now,
  onMove,
  disabled,
  isBlocked,
}: {
  day: DailySchedule
  now: Date
  onMove?: TimelineMove
  disabled?: boolean
  isBlocked?: (task: Task) => boolean
}) {
  const scaleRef = useRef<HTMLDivElement>(null)
  const session = useRef<Drag | null>(null)
  const [drag, setDrag] = useState<Drag | null>(null)
  const [announcement, setAnnouncement] = useState('')
  const suppressClick = useRef(0)
  const canMove = (task: Task) =>
    !!onMove && !disabled && !isBlocked?.(task) && canDragTask(day, task, now)
  const drop = drag?.active ? timelineDrop(day, drag.task, drag.start, now) : null
  const reset = () => {
    const previous = session.current
    session.current = null
    setDrag(null)
    if (previous?.pointer?.element.hasPointerCapture?.(previous.pointer.id))
      previous.pointer.element.releasePointerCapture(previous.pointer.id)
  }
  const cancel = () => {
    if (session.current?.active) {
      suppressClick.current = Date.now() + 400
      setAnnouncement('Перенос отменён. Время задачи не изменилось.')
    }
    reset()
  }
  const finish = () => {
    const selected = session.current
    if (!selected) return
    const placement = timelineDrop(day, selected.task, selected.start, now)
    const currentTask = day.tasks.find((task) => task.id === selected.task.id)
    const changed = selected.active && placement.start !== selected.original
    if (selected.active) suppressClick.current = Date.now() + 400
    reset()
    if (!changed) return
    if (
      !currentTask ||
      !canMove(currentTask) ||
      currentTask.version !== selected.task.version ||
      day.schedule?.version !== selected.version
    ) {
      setAnnouncement('План изменился. Повторите перенос по обновлённому расписанию.')
      return
    }
    if (placement.error) {
      setAnnouncement(placement.error)
      return
    }
    setAnnouncement('Сохраняем новое время и закрепляем задачу…')
    void onMove?.(currentTask, day.date, new Date(placement.start).toISOString())
  }
  const updatePointer = useEffectEvent(() => {
    const selected = session.current
    const pointer = selected?.pointer
    const scale = scaleRef.current
    if (!selected || !pointer || !scale) return
    if (!selected.active && Math.abs(pointer.y - pointer.originY) < 6) return
    const proposed =
      selected.timelineStart +
      ((pointer.y - scale.getBoundingClientRect().top - pointer.offset) /
        TIMELINE_PIXELS_PER_MINUTE) *
        60_000
    const placement = timelineDrop(day, selected.task, proposed, now)
    const next = { ...selected, active: true, start: placement.start }
    session.current = next
    setDrag(next)
  })
  const pointerMove = useEffectEvent((event: globalThis.PointerEvent) => {
    const selected = session.current
    const pointer = selected?.pointer
    if (!selected || !pointer || event.pointerId !== pointer.id) return
    session.current = { ...selected, pointer: { ...pointer, y: event.clientY } }
    updatePointer()
    if (session.current?.active) event.preventDefault()
  })
  const pointerUp = useEffectEvent((event: globalThis.PointerEvent) => {
    if (event.pointerId === session.current?.pointer?.id) finish()
  })
  const pointerCancel = useEffectEvent((event: globalThis.PointerEvent) => {
    if (event.pointerId === session.current?.pointer?.id) cancel()
  })
  const cancelCurrent = useEffectEvent(cancel)
  const escape = useEffectEvent((event: globalThis.KeyboardEvent) => {
    if (event.key === 'Escape' && session.current) {
      event.preventDefault()
      cancel()
    }
  })
  useEffect(() => {
    window.addEventListener('pointermove', pointerMove, { passive: false })
    window.addEventListener('pointerup', pointerUp)
    window.addEventListener('pointercancel', pointerCancel)
    window.addEventListener('keydown', escape)
    window.addEventListener('blur', cancelCurrent)
    window.addEventListener('scroll', updatePointer, true)
    return () => {
      window.removeEventListener('pointermove', pointerMove)
      window.removeEventListener('pointerup', pointerUp)
      window.removeEventListener('pointercancel', pointerCancel)
      window.removeEventListener('keydown', escape)
      window.removeEventListener('blur', cancelCurrent)
      window.removeEventListener('scroll', updatePointer, true)
      session.current = null
    }
  }, [])
  const dragPointerId = drag?.pointer?.id
  useEffect(() => {
    if (dragPointerId === undefined) return
    let frame: number
    const scroll = () => {
      const current = session.current
      if (current?.active && current.pointer) {
        const y = current.pointer.y
        const dy = y < 56 ? -12 : y > window.innerHeight - 56 ? 12 : 0
        if (dy) window.scrollBy(0, dy)
      }
      frame = requestAnimationFrame(scroll)
    }
    frame = requestAnimationFrame(scroll)
    return () => cancelAnimationFrame(frame)
  }, [dragPointerId])
  const begin = (task: Task, slotId: string, start: number, timelineStart: number) => ({
    task,
    slotId,
    original: start,
    start,
    timelineStart,
    version: day.schedule?.version,
    active: false,
  })
  return {
    scaleRef,
    drag,
    drop,
    announcement,
    canMove,
    onClickCapture: (event: MouseEvent) => {
      if (Date.now() < suppressClick.current) {
        event.preventDefault()
        event.stopPropagation()
        suppressClick.current = 0
      }
    },
    lostPointerCapture: (pointerId: number) => {
      if (session.current?.pointer?.id === pointerId) cancel()
    },
    blurHandle: () => {
      if (session.current && !session.current.pointer) cancel()
    },
    pointerDown: (
      event: PointerEvent<HTMLElement>,
      task: Task,
      slotId: string,
      start: number,
      timelineStart: number,
      handle = false,
    ) => {
      if (
        !canMove(task) ||
        session.current ||
        event.button !== 0 ||
        !event.isPrimary ||
        (event.pointerType === 'touch' && !handle)
      )
        return
      const scale = scaleRef.current
      if (!scale) return
      event.currentTarget.setPointerCapture?.(event.pointerId)
      session.current = {
        ...begin(task, slotId, start, timelineStart),
        pointer: {
          id: event.pointerId,
          y: event.clientY,
          originY: event.clientY,
          element: event.currentTarget,
          offset:
            event.clientY -
            scale.getBoundingClientRect().top -
            ((start - timelineStart) / 60_000) * TIMELINE_PIXELS_PER_MINUTE,
        },
      }
    },
    keyDown: (
      event: KeyboardEvent,
      task: Task,
      slotId: string,
      start: number,
      timelineStart: number,
    ) => {
      if (!canMove(task)) return
      const selected = session.current
      if (event.key === ' ' || event.key === 'Enter') {
        event.preventDefault()
        if (selected?.active) finish()
        else {
          const next = { ...begin(task, slotId, start, timelineStart), active: true }
          session.current = next
          setDrag(next)
        }
      } else if (
        selected?.active &&
        !selected.pointer &&
        selected.slotId === slotId &&
        ['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)
      ) {
        event.preventDefault()
        const proposed =
          event.key === 'Home'
            ? -Number.MAX_SAFE_INTEGER
            : event.key === 'End'
              ? Number.MAX_SAFE_INTEGER
              : selected.start +
                (event.key === 'ArrowUp' ? -1 : 1) * DRAG_STEP_MS * (event.shiftKey ? 3 : 1)
        const next = { ...selected, start: timelineDrop(day, task, proposed, now).start }
        session.current = next
        setDrag(next)
      } else if (selected && event.key === 'Tab') cancel()
    },
  }
}
