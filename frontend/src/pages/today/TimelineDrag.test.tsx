import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { DAILY_SCHEDULE_FIXTURES } from '@/shared/fixtures/planning'
import { DailyTimeline } from './DailyTimeline'

const now = new Date('2026-11-11T04:42:00Z')
const fixture = DAILY_SCHEDULE_FIXTURES.normal
const task = { ...fixture.tasks[2], duration_min: 30, actual_start: null }
const slot = fixture.slots.find((slot) => slot.kind === 'task' && slot.task_id === task.id)!
const day = {
  ...fixture,
  tasks: [task],
  slots: [{ ...slot, end_at: new Date(Date.parse(slot.start_at) + 30 * 60_000).toISOString() }],
}
const handle = () => screen.getByRole('button', { name: `Перетащить задачу «${task.title}»` })

it('moves from the keyboard with an absolute timestamp and the displayed local date', async () => {
  const move = vi.fn().mockResolvedValue(true),
    open = vi.fn()
  render(<DailyTimeline day={day} now={now} onTaskSelect={open} onTaskMove={move} />)
  handle().focus()
  await userEvent.keyboard(' {ArrowDown}{Enter}')
  expect(move).toHaveBeenCalledExactlyOnceWith(
    task,
    day.date,
    new Date(Date.parse(slot.start_at) + 5 * 60_000).toISOString(),
  )
  expect(open).not.toHaveBeenCalled()
})

it('cancels a keyboard drag and keeps ordinary task clicks working', async () => {
  const move = vi.fn().mockResolvedValue(true),
    open = vi.fn()
  render(<DailyTimeline day={day} now={now} onTaskSelect={open} onTaskMove={move} />)
  handle().focus()
  await userEvent.keyboard(' {ArrowDown}{Escape}')
  expect(move).not.toHaveBeenCalled()
  expect(handle()).toHaveAttribute('aria-pressed', 'false')
  expect(screen.getByRole('status')).toHaveTextContent('Перенос отменён')
})

it('rejects a drop into occupied time without sending a request', async () => {
  const move = vi.fn().mockResolvedValue(true)
  const other = { ...task, id: fixture.tasks[3].id, title: 'Другая задача' }
  render(
    <DailyTimeline
      day={{
        ...day,
        tasks: [task, other],
        slots: [
          ...day.slots,
          {
            ...slot,
            kind: 'task',
            id: 'other-slot',
            task_id: other.id,
            start_at: new Date(Date.parse(slot.start_at) + 30 * 60_000).toISOString(),
            end_at: new Date(Date.parse(slot.start_at) + 60 * 60_000).toISOString(),
          },
        ],
      }}
      now={now}
      onTaskSelect={vi.fn()}
      onTaskMove={move}
    />,
  )
  handle().focus()
  await userEvent.keyboard(' {ArrowDown}{Enter}')
  expect(move).not.toHaveBeenCalled()
  expect(screen.getByRole('status')).toHaveTextContent('Это время занято')
})

it('sends one pointer drop and suppresses the click after dragging', () => {
  const move = vi.fn().mockResolvedValue(true),
    open = vi.fn()
  const NativePointerEvent = window.PointerEvent
  vi.stubGlobal(
    'PointerEvent',
    class extends MouseEvent {
      pointerId = 1
      isPrimary = true
      pointerType = 'mouse'
    },
  )
  const view = render(<DailyTimeline day={day} now={now} onTaskSelect={open} onTaskMove={move} />)
  const card = screen.getByRole('button', { name: new RegExp(`^${task.title}\\.`) })
  fireEvent.pointerDown(card, { button: 0, clientY: 100 })
  fireEvent.pointerMove(window, { clientY: 112 })
  fireEvent.pointerUp(window, { clientY: 112 })
  fireEvent.click(card)
  expect(move).toHaveBeenCalledExactlyOnceWith(
    task,
    day.date,
    new Date(Date.parse(slot.start_at) + 10 * 60_000).toISOString(),
  )
  expect(open).not.toHaveBeenCalled()
  view.unmount()
  if (NativePointerEvent) vi.stubGlobal('PointerEvent', NativePointerEvent)
})

it('does not send a stale placement after the schedule changes during a drag', async () => {
  const move = vi.fn().mockResolvedValue(true)
  const view = render(
    <DailyTimeline day={day} now={now} onTaskSelect={vi.fn()} onTaskMove={move} />,
  )
  handle().focus()
  await userEvent.keyboard(' {ArrowDown}')
  view.rerender(
    <DailyTimeline
      day={{ ...day, schedule: { ...day.schedule!, version: day.schedule!.version + 1 } }}
      now={now}
      onTaskSelect={vi.fn()}
      onTaskMove={move}
    />,
  )
  await userEvent.keyboard('{Enter}')
  expect(move).not.toHaveBeenCalled()
  expect(screen.getByRole('status')).toHaveTextContent('План изменился')
})

it('hides drag controls while a mutation is in flight or the task has started', () => {
  const move = vi.fn().mockResolvedValue(true)
  const view = render(<DailyTimeline day={day} now={now} onTaskMove={move} movesDisabled />)
  expect(screen.queryByRole('button', { name: /Перетащить задачу/ })).not.toBeInTheDocument()
  view.rerender(
    <DailyTimeline
      day={day}
      now={new Date(Date.parse(slot.start_at) + 60_000)}
      onTaskMove={move}
    />,
  )
  expect(screen.queryByRole('button', { name: /Перетащить задачу/ })).not.toBeInTheDocument()
})
