import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { DAILY_SCHEDULE_FIXTURES } from '@/shared/fixtures/planning'
import { DailyTimeline } from './DailyTimeline'
import { TimelinePreviewPage } from './TimelinePreviewPage'

const now = new Date('2026-11-11T04:42:00Z')
const normal = DAILY_SCHEDULE_FIXTURES.normal

describe('daily timeline', () => {
  it('keeps overlapping and all-day events individually accessible', async () => {
    const event = {
      provider: 'google' as const,
      is_busy: true,
      start_at: '2026-11-11T12:45:00Z',
      end_at: '2026-11-11T13:00:00Z',
    }
    const day = {
      ...normal,
      external_events: [
        { ...event, id: 'a', title: 'Звонок' },
        { ...event, id: 'b', title: 'Встреча' },
        {
          ...event,
          id: 'c',
          provider: 'yandex' as const,
          title: 'Праздник',
          start_at: null,
          end_at: null,
        },
      ],
    }
    render(<DailyTimeline day={day} now={now} />)
    expect(screen.getByRole('button', { name: /Звонок.*17:45/ })).toBeEnabled()
    expect(screen.getByRole('button', { name: /Праздник.*Весь день/ })).toBeEnabled()
    const meeting = screen.getByRole('button', { name: /Встреча.*17:45/ })
    expect(meeting.querySelector('img[data-provider-logo="google"]')).toBeInTheDocument()
    expect(
      screen
        .getByRole('button', { name: /Праздник.*Весь день/ })
        .querySelector('img[data-provider-logo="yandex"]'),
    ).toBeInTheDocument()
    meeting.focus()
    await userEvent.keyboard('{Enter}')
    expect(screen.getByRole('dialog', { name: 'Встреча' })).toHaveTextContent('Google Календарь')
    await userEvent.keyboard('{Escape}')
    expect(meeting).toHaveFocus()
  })
  it('keeps a one-minute free interval within its actual time boundaries in calendar mode', () => {
    render(
      <DailyTimeline
        day={normal}
        now={now}
        variant="calendar"
        freeWindows={[{ start_at: '2026-11-11T04:30:00Z', end_at: '2026-11-11T04:31:00Z' }]}
      />,
    )
    const gap = screen.getByRole('note', { name: 'Свободно 09:30–09:31 · 1 мин' })
    expect(parseFloat(gap.style.height)).toBeGreaterThan(0)
    expect(parseFloat(gap.style.top) + parseFloat(gap.style.height)).toBeLessThanOrEqual(109.2)
    expect(screen.getByRole('article', { name: /^Разобрать почту/ })).toBeVisible()
  })
  it('omits the outside-window caption when there is too little space before the first task', () => {
    const day = structuredClone(normal)
    day.work_start = '13:00:00'
    day.slots = [
      { ...day.slots[2], start_at: '2026-11-11T08:00:00Z', end_at: '2026-11-11T09:00:00Z' },
    ]
    render(<DailyTimeline day={day} now={new Date('2026-11-11T07:40:00Z')} onTaskMove={vi.fn()} />)
    expect(screen.queryByText(/До рабочего окна/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Перетаскивание закрепляет/)).not.toBeInTheDocument()
    expect(screen.getByRole('article', { name: /^Подготовка к экзамену/ })).toHaveTextContent(
      '13:00–14:00',
    )
  })

  it('keeps a deleted historical interval visible when no current tasks remain', () => {
    const slot = normal.slots[0]
    render(
      <DailyTimeline
        day={{
          ...normal,
          tasks: [],
          slots: [{ ...slot, kind: 'history', task_id: null, is_pinned: false }],
        }}
        now={new Date(Date.parse(slot.end_at) + 60_000)}
      />,
    )
    expect(
      screen.getByRole('article', { name: /Удалённая задача.*Прошедший интервал/ }),
    ).toBeVisible()
    expect(screen.getByText('история дня', { exact: false })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Удалённая задача/ })).not.toBeInTheDocument()
  })
  it('shows the cycle legend and aligns each rail segment with its interval and task type', () => {
    const { container } = render(<DailyTimeline day={normal} now={now} />)
    expect(screen.getByText('окна по циклам')).toBeInTheDocument()
    const rail = container.querySelector('[aria-hidden="true"][style*="height"]')!
    const intervals = container.querySelectorAll<HTMLElement>('[data-slot-id]')
    expect(rail.children).toHaveLength(intervals.length)
    intervals.forEach((interval, index) => {
      const segment = rail.children[index] as HTMLElement
      expect(segment.dataset.type).toBe(interval.dataset.type)
      expect(segment.style.top).toBe(interval.style.top)
      expect(segment.style.height).toBe(interval.style.height)
    })
  })

  it('reveals completed tasks without slots and opens their details', async () => {
    const day = structuredClone(normal)
    day.slots = []
    const select = vi.fn()
    render(<DailyTimeline day={day} now={now} onTaskSelect={select} />)
    const summary = screen.getByRole('button', { name: /2 задачи выполнены/ })
    expect(screen.queryByRole('list', { name: 'Выполненные задачи' })).not.toBeInTheDocument()
    await userEvent.click(summary)
    const list = screen.getByRole('list', { name: 'Выполненные задачи' })
    const completed = day.tasks.filter((task) => task.status === 'done')
    expect(within(list).getAllByRole('listitem')).toHaveLength(completed.length)
    await userEvent.click(within(list).getByRole('button', { name: completed[0].title }))
    expect(select).toHaveBeenCalledWith(completed[0])
    await userEvent.click(summary)
    expect(screen.queryByRole('list', { name: 'Выполненные задачи' })).not.toBeInTheDocument()
  })

  it('shows four distinct task types and separates breaks, lunch and rest', () => {
    const { container } = render(<DailyTimeline day={normal} now={now} />)
    for (const type of ['intellectual', 'creative', 'physical', 'routine']) {
      expect(container.querySelector(`[data-kind="task"][data-type="${type}"]`)).toBeInTheDocument()
    }
    for (const kind of ['break', 'rest']) {
      expect(container.querySelector(`[data-kind="${kind}"]`)).toHaveAttribute('data-type', 'rest')
    }
    expect(container.querySelector('[data-kind="lunch"]')).toHaveAttribute('data-type', 'routine')
    const exam = screen.getByRole('article', { name: /^Подготовка к экзамену/ })
    expect(exam).toHaveTextContent('10:00–11:30')
    expect(exam.parentElement).toHaveStyle({ height: '108px' })
    expect(screen.getByLabelText('Сейчас 09:42')).toBeInTheDocument()
  })

  it('opens a task from the keyboard and exposes the full long title', async () => {
    const select = vi.fn()
    render(<DailyTimeline day={normal} now={now} onTaskSelect={select} />)
    const task = normal.tasks[3]
    const button = within(screen.getByRole('list', { name: 'Интервалы расписания' })).getByRole(
      'button',
      { name: new RegExp(`^${task.title}`) },
    )
    button.focus()
    await userEvent.keyboard('{Enter}')
    expect(select).toHaveBeenCalledWith(task)
    expect(button.getAttribute('aria-label')).toContain('Творческая')
  })

  it('expands completed tasks and collapses them without changing the remaining intervals', async () => {
    render(<DailyTimeline day={normal} now={now} />)
    expect(screen.queryByRole('article', { name: /^Разобрать почту/ })).not.toBeInTheDocument()
    const completed = screen.getByRole('button', { name: /2 задачи выполнены · 08:00–09:30/ })
    await userEvent.click(completed)
    expect(completed).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('article', { name: /^Разобрать почту/ })).toHaveTextContent(
      '08:00–08:30',
    )
    await userEvent.click(completed)
    expect(screen.queryByRole('article', { name: /^Разобрать почту/ })).not.toBeInTheDocument()
    expect(screen.getByRole('article', { name: /^Подготовка к экзамену/ })).toHaveTextContent(
      '10:00–11:30',
    )
  })

  it('shows an empty day with the hour scale and an add-task action', async () => {
    const create = vi.fn()
    const { container } = render(
      <DailyTimeline day={DAILY_SCHEDULE_FIXTURES.empty} now={now} onCreateTask={create} />,
    )
    expect(screen.getByRole('status')).toHaveTextContent('На сегодня задач нет')
    expect(screen.getByLabelText('Сейчас 09:42')).toBeInTheDocument()
    expect(screen.getByText('08:00')).toBeInTheDocument()
    expect(screen.getByText('18:00')).toBeInTheDocument()
    expect(container.querySelectorAll('[data-slot-id]')).toHaveLength(0)
    expect(container.querySelector('[aria-hidden="true"][style*="height"]')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Добавить задачу' }))
    expect(create).toHaveBeenCalledWith('2026-11-11')
  })

  it('starts a new task from a genuine free hour', async () => {
    const create = vi.fn()
    render(<DailyTimeline day={normal} now={now} onCreateTask={create} />)
    await userEvent.click(
      screen.getByRole('button', { name: /Добавить задачу: Свободно 17:00–18:00/ }),
    )
    expect(create).toHaveBeenCalledWith('2026-11-11', '17:00')
  })

  it('keeps very short tasks accessible by their full label', async () => {
    const day = structuredClone(normal)
    day.slots = [
      { ...day.slots[2], start_at: '2026-11-11T05:00:00Z', end_at: '2026-11-11T05:05:00Z' },
    ]
    const select = vi.fn()
    render(<DailyTimeline day={day} now={now} onTaskSelect={select} />)
    const card = screen.getByRole('button', { name: /^Подготовка к экзамену\. 10:00–10:05/ })
    expect(card.parentElement).toHaveStyle({ height: '6px' })
    card.focus()
    await userEvent.keyboard('{Enter}')
    expect(select).toHaveBeenCalledWith(day.tasks[2])
  })

  it('shows a readable error for an invalid interval', () => {
    render(<DailyTimeline day={{ ...normal, tasks: [] }} now={now} />)
    expect(screen.getByRole('alert')).toHaveTextContent('Не удалось показать план дня')
  })

  it('switches demo days and reuses the editor and creation forms without writing to the API', async () => {
    render(<TimelinePreviewPage />)
    await userEvent.click(screen.getByRole('button', { name: /^Подготовка к экзамену\./ }))
    expect(screen.getByRole('dialog', { name: 'Подготовка к экзамену' })).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: 'Название' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Изменить' }))
    expect(screen.getByRole('dialog', { name: 'Редактировать задачу' })).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Название' })).toHaveValue('Подготовка к экзамену')
    await userEvent.keyboard('{Escape}')
    expect(screen.getByRole('dialog', { name: 'Подготовка к экзамену' })).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    await userEvent.click(screen.getByRole('radio', { name: 'Пустой день' }))
    await userEvent.click(screen.getByRole('button', { name: 'Добавить задачу' }))
    expect(screen.getByRole('dialog', { name: 'Новая задача' })).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('radio', { name: 'Перегруженный день' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Импортировать из календаря' }))
    expect(screen.getByText('Импорт из календаря пока не подключён.')).toBeInTheDocument()
    expect(fetch).not.toHaveBeenCalled()
  })
})
