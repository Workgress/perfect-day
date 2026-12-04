import { act, fireEvent, render, screen } from '@testing-library/react'
import { Toast, TOAST_DURATION_MS } from './Toast'

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())
const advance = (ms: number) => act(() => vi.advanceTimersByTime(ms))

it('dismisses after six seconds and cancels the timer on unmount', () => {
  const dismiss = vi.fn()
  const view = render(<Toast onDismiss={dismiss}>Задача добавлена</Toast>)
  advance(TOAST_DURATION_MS - 1)
  expect(dismiss).not.toHaveBeenCalled()
  advance(1)
  expect(dismiss).toHaveBeenCalledOnce()
  view.unmount()
  advance(TOAST_DURATION_MS)
  expect(dismiss).toHaveBeenCalledOnce()
})

it('pauses on hover and resumes the remaining time', () => {
  const dismiss = vi.fn()
  render(<Toast onDismiss={dismiss}>Задача добавлена</Toast>)
  advance(2000)
  fireEvent.pointerEnter(screen.getByRole('status'))
  advance(10000)
  expect(dismiss).not.toHaveBeenCalled()
  fireEvent.pointerLeave(screen.getByRole('status'))
  advance(3999)
  expect(dismiss).not.toHaveBeenCalled()
  advance(1)
  expect(dismiss).toHaveBeenCalledOnce()
})

it('stays visible while an action has focus, including when moving between actions', () => {
  const dismiss = vi.fn()
  render(
    <>
      <Toast onDismiss={dismiss}>
        <button>Открыть</button>
        <button>Закрыть</button>
      </Toast>
      <button>Снаружи</button>
    </>,
  )
  advance(2000)
  act(() => screen.getByText('Открыть').focus())
  advance(10000)
  act(() => screen.getByText('Закрыть').focus())
  advance(10000)
  expect(dismiss).not.toHaveBeenCalled()
  act(() => screen.getByText('Снаружи').focus())
  advance(4000)
  expect(dismiss).toHaveBeenCalledOnce()
})

it('keeps focus and hover pauses independent', () => {
  const dismiss = vi.fn()
  render(
    <>
      <Toast onDismiss={dismiss}>
        <button>Открыть</button>
      </Toast>
      <button>Снаружи</button>
    </>,
  )
  fireEvent.pointerEnter(screen.getByRole('status'))
  act(() => screen.getByText('Открыть').focus())
  fireEvent.pointerLeave(screen.getByRole('status'))
  advance(10000)
  expect(dismiss).not.toHaveBeenCalled()
  act(() => screen.getByText('Снаружи').focus())
  advance(TOAST_DURATION_MS)
  expect(dismiss).toHaveBeenCalledOnce()
})

it('does not count time spent in a hidden tab', () => {
  const dismiss = vi.fn()
  render(<Toast onDismiss={dismiss}>Готово</Toast>)
  advance(1000)
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
  fireEvent(document, new Event('visibilitychange'))
  advance(10000)
  expect(dismiss).not.toHaveBeenCalled()
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
  fireEvent(document, new Event('visibilitychange'))
  advance(5000)
  expect(dismiss).toHaveBeenCalledOnce()
  vi.restoreAllMocks()
})

it('uses the latest callback without restarting the timer on rerender', () => {
  const first = vi.fn(),
    latest = vi.fn()
  const view = render(<Toast onDismiss={first}>Готово</Toast>)
  advance(2000)
  view.rerender(<Toast onDismiss={latest}>Готово</Toast>)
  advance(4000)
  expect(first).not.toHaveBeenCalled()
  expect(latest).toHaveBeenCalledOnce()
})

it('does not dismiss after unmounting before the timeout', () => {
  const dismiss = vi.fn()
  const view = render(<Toast onDismiss={dismiss}>Готово</Toast>)
  advance(1000)
  view.unmount()
  advance(TOAST_DURATION_MS)
  expect(dismiss).not.toHaveBeenCalled()
})
