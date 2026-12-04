import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { renderWithProviders } from '@/test/renderWithProviders'
import { useSessionStore } from '@/stores/session'
import { CalendarCriticalNotice } from './CalendarCriticalNotice'

const date = '2026-11-11'
function response(from = date, to = date, days = true, timezone = 'Asia/Yekaterinburg') {
  return Response.json({
    timezone,
    algorithm_version: 'test',
    start: from,
    end: to,
    days: days
      ? [
          {
            date: from,
            level: 1,
            kind: 'single',
            crossings: [{ cycle: 'emotional', at: `${from}T12:00:00+05:00` }],
          },
        ]
      : [],
  })
}
function renderNotice() {
  return renderWithProviders(
    <MemoryRouter>
      <CalendarCriticalNotice date={date} />
    </MemoryRouter>,
  )
}
describe('calendar critical days', () => {
  beforeEach(() => {
    useSessionStore
      .getState()
      .signIn({
        accessToken: 'critical-test',
        user: { name: 'Анна', birthDate: '2003-09-20', chronotype: 'lark' },
      })
    useSessionStore.setState({ timezone: 'Asia/Yekaterinburg' })
  })
  it('shows the cycle and links to the forecast for the selected date', async () => {
    const request = vi.fn<typeof fetch>(async () => response())
    vi.stubGlobal('fetch', request)
    renderNotice()
    expect(
      await screen.findByRole('link', { name: 'Отметка у нуля · эмоциональный цикл' }),
    ).toHaveAttribute('href', '/biorhythms?period=week&date=2026-11-11')
    const url = new URL(String(request.mock.calls[0]?.[0]))
    expect(url.searchParams.get('from')).toBe(date)
    expect(url.searchParams.get('to')).toBe(date)
  })
  it('leaves ordinary days without a banner', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => response(date, date, false)),
    )
    renderNotice()
    await waitFor(() =>
      expect(screen.queryByText('Проверяем отметки у нуля…')).not.toBeInTheDocument(),
    )
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(screen.queryByText(/Не удалось/)).not.toBeInTheDocument()
  })
  it('shows a loading state and recovers after a failed request', async () => {
    let resolve!: (value: Response) => void
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((done) => {
            resolve = done
          }),
      ),
    )
    renderNotice()
    expect(screen.getByRole('status')).toHaveTextContent('Проверяем отметки у нуля…')
    await act(async () =>
      resolve(
        Response.json(
          { error: { code: 'INTERNAL_ERROR', message: 'Unavailable' } },
          { status: 500 },
        ),
      ),
    )
    expect(await screen.findByText('Не удалось проверить отметки у нуля.')).toBeVisible()
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => response()),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Повторить проверку' }))
    expect(await screen.findByRole('link')).toBeVisible()
  })
  it('rejects marks returned in a different timezone', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => response(date, date, true, 'UTC')),
    )
    renderNotice()
    expect(await screen.findByText('Не удалось проверить отметки у нуля.')).toBeVisible()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })
  it('does not show a previous account response after sign-out', async () => {
    let resolve!: (value: Response) => void
    const request = vi.fn<typeof fetch>(
      () =>
        new Promise<Response>((done) => {
          resolve = done
        }),
    )
    vi.stubGlobal('fetch', request)
    renderNotice()
    await waitFor(() => expect(request).toHaveBeenCalledOnce())
    await act(async () => useSessionStore.getState().signOut())
    expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true)
    await act(async () => resolve(response()))
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })
})
