import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { localDate } from '@/shared/lib/dateTime'
import { useSessionStore } from '@/stores/session'
import { CalendarPage } from './CalendarPage'
import { renderWithProviders } from '@/test/renderWithProviders'

function renderCalendar(path = '/calendar?date=2026-12-04&view=week') {
  const router = createMemoryRouter([{ path: '/calendar', element: <CalendarPage /> }], {
    initialEntries: [path],
  })
  renderWithProviders(<RouterProvider router={router} />)
  return router
}

describe('calendar date controls', () => {
  it('restores date and mode from a direct link', () => {
    renderCalendar('/calendar?date=2026-12-31&view=month')
    expect(screen.getByRole('radio', { name: 'Месяц' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByLabelText('Выбрать дату')).toHaveValue('2026-12-31')
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('декабрь 2026')
    expect(screen.getByRole('button', { name: /31 декабря 2026/ }).closest('li')).toHaveAttribute(
      'data-selected',
      'true',
    )
  })

  it('preserves the selected date and unrelated URL parameters when changing modes', async () => {
    const router = renderCalendar('/calendar?date=2026-12-04&view=week&source=link')
    await userEvent.click(screen.getByRole('radio', { name: 'День' }))
    const params = new URLSearchParams(router.state.location.search)
    expect(params.get('date')).toBe('2026-12-04')
    expect(params.get('view')).toBe('day')
    expect(params.get('source')).toBe('link')
    expect(screen.queryByRole('list', { name: 'Даты выбранного периода' })).not.toBeInTheDocument()
  })

  it('moves by the selected period and restores state on browser back and forward', async () => {
    const router = renderCalendar('/calendar?date=2026-12-31&view=month')
    await userEvent.click(screen.getByRole('button', { name: 'Следующий месяц' }))
    expect(screen.getByLabelText('Выбрать дату')).toHaveValue('2027-01-31')
    await userEvent.click(screen.getByRole('button', { name: 'Предыдущий месяц' }))
    expect(screen.getByLabelText('Выбрать дату')).toHaveValue('2026-12-31')
    await act(() => router.navigate(-1))
    expect(screen.getByLabelText('Выбрать дату')).toHaveValue('2027-01-31')
    await act(() => router.navigate(1))
    expect(screen.getByLabelText('Выбрать дату')).toHaveValue('2026-12-31')
  })

  it('moves a week and allows choosing an exact date', async () => {
    const router = renderCalendar()
    await userEvent.click(screen.getByRole('button', { name: 'Следующая неделя' }))
    expect(screen.getByLabelText('Выбрать дату')).toHaveValue('2026-12-11')
    fireEvent.change(screen.getByLabelText('Выбрать дату'), { target: { value: '2027-02-28' } })
    expect(new URLSearchParams(router.state.location.search).get('date')).toBe('2027-02-28')
    await userEvent.click(screen.getByRole('button', { name: /22 февраля 2027/ }))
    expect(screen.getByLabelText('Выбрать дату')).toHaveValue('2027-02-22')
  })

  it('uses the profile timezone for Today and retains the mode', async () => {
    useSessionStore.setState({ timezone: 'Pacific/Kiritimati' })
    const router = renderCalendar('/calendar?date=2026-01-01&view=month')
    await userEvent.click(screen.getByRole('button', { name: 'Сегодня' }))
    expect(new URLSearchParams(router.state.location.search).get('date')).toBe(
      localDate(new Date(), 'Pacific/Kiritimati'),
    )
    expect(screen.getByRole('radio', { name: 'Месяц' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByRole('button', { current: 'date' }).closest('li')).toHaveAttribute(
      'data-selected',
      'true',
    )
  })
  it('uses the updated timezone across the date boundary when returning to Today', async () => {
    useSessionStore.setState({ timezone: 'Pacific/Kiritimati' })
    renderCalendar('/calendar?date=2026-01-01&view=month')
    await userEvent.click(screen.getByRole('button', { name: 'Сегодня' }))
    const first = localDate(new Date(), 'Pacific/Kiritimati')
    expect(screen.getByLabelText('Выбрать дату')).toHaveValue(first)
    act(() => useSessionStore.setState({ timezone: 'Etc/GMT+12' }))
    await userEvent.click(screen.getByRole('button', { name: 'Сегодня' }))
    const second = localDate(new Date(), 'Etc/GMT+12')
    expect(second).not.toBe(first)
    expect(screen.getByLabelText('Выбрать дату')).toHaveValue(second)
    expect(screen.getByRole('radio', { name: 'Месяц' })).toHaveAttribute('aria-checked', 'true')
  })

  it('normalizes invalid parameters without adding a history entry', async () => {
    const router = renderCalendar('/calendar?date=2026-02-30&view=unknown&source=link')
    await waitFor(() =>
      expect(new URLSearchParams(router.state.location.search).get('view')).toBe('week'),
    )
    expect(router.state.historyAction).toBe('REPLACE')
    expect(new URLSearchParams(router.state.location.search).get('date')).toBe(
      localDate(new Date(), 'UTC'),
    )
    expect(new URLSearchParams(router.state.location.search).get('source')).toBe('link')
  })

  it('supports keyboard mode switching and disables navigation past the date limit', async () => {
    renderCalendar('/calendar?date=9999-12-31&view=month')
    expect(screen.getByRole('button', { name: 'Следующий месяц' })).toBeDisabled()
    screen.getByRole('radio', { name: 'Месяц' }).focus()
    await userEvent.keyboard('{Home}')
    expect(screen.getByRole('radio', { name: 'День' })).toHaveFocus()
    expect(screen.getByRole('radio', { name: 'День' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByRole('button', { name: 'Следующий день' })).toBeDisabled()
  })
})
