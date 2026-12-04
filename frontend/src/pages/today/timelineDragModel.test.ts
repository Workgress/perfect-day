import { DAILY_SCHEDULE_FIXTURES } from '@/shared/fixtures/planning'
import { canDragTask, timelineDrop } from './timelineDragModel'

const now = new Date('2026-11-11T04:42:00Z')
const fixture = DAILY_SCHEDULE_FIXTURES.normal
const task = { ...fixture.tasks[2], duration_min: 30, actual_start: null }
const day = {
  ...fixture,
  tasks: [task],
  slots: fixture.slots.filter((slot) => slot.kind === 'task' && slot.task_id === task.id),
}
const at = (clock: string) => Date.parse(`${day.date}T${clock}:00+05:00`)

it('allows future pinned tasks but protects started, finished and historical intervals', () => {
  expect(canDragTask(day, { ...task, is_pinned: true }, now)).toBe(true)
  expect(
    canDragTask(day, { ...task, actual_start: new Date(at('09:40')).toISOString() }, now),
  ).toBe(false)
  expect(canDragTask(day, { ...task, status: 'done' }, now)).toBe(false)
  expect(canDragTask(day, task, new Date(at('10:05')))).toBe(false)
  expect(canDragTask(day, task, new Date(at('12:00')))).toBe(false)
})

it('snaps to five minutes and clamps the full duration to the remaining work window', () => {
  expect(timelineDrop(day, task, at('11:02'), now)).toEqual({ start: at('11:00'), error: null })
  expect(timelineDrop(day, task, at('08:00'), now)).toEqual({ start: at('09:45'), error: null })
  expect(timelineDrop(day, task, at('23:00'), now)).toEqual({ start: at('17:30'), error: null })
})

it('rejects overlaps with other tasks and system reservations but allows future breaks', () => {
  const slot = {
    ...day.slots[0],
    start_at: new Date(at('11:00')).toISOString(),
    end_at: new Date(at('11:30')).toISOString(),
  }
  const other = { ...task, id: fixture.tasks[3].id }
  const occupied = {
    ...day,
    tasks: [task, other],
    slots: [...day.slots, { ...slot, kind: 'task' as const, task_id: other.id }],
  }
  expect(timelineDrop(occupied, task, at('11:00'), now).error).toMatch(/занято/)
  expect(
    timelineDrop(
      { ...day, slots: [...day.slots, { ...slot, kind: 'lunch', task_id: null }] },
      task,
      at('11:00'),
      now,
    ).error,
  ).toMatch(/занято/)
  expect(
    timelineDrop(
      { ...day, slots: [...day.slots, { ...slot, kind: 'break', task_id: null }] },
      task,
      at('11:00'),
      now,
    ).error,
  ).toBeNull()
})

it('reports when the full task no longer fits today', () => {
  expect(timelineDrop(day, task, at('17:50'), new Date(at('17:50'))).error).toMatch(/недостаточно/)
})
