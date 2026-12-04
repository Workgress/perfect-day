import type { ReactNode } from 'react'
import type { Task } from '@/shared/model/task'

export function CalendarTaskButton({
  task,
  onSelect,
  selectedTaskId,
  className,
  label,
  children,
  fallback = 'span',
}: {
  task: Task
  onSelect?: (task: Task) => void
  selectedTaskId?: string
  className?: string
  label?: string
  children: ReactNode
  fallback?: 'span' | 'article'
}) {
  const attributes = {
    className,
    'data-kind': 'task',
    'data-type': task.type,
    'data-status': task.status,
    'aria-label': label,
    title: label,
    'data-selected': task.id === selectedTaskId || undefined,
  }
  if (!onSelect) {
    const Tag = fallback
    return <Tag {...attributes}>{children}</Tag>
  }
  return (
    <button
      {...attributes}
      type="button"
      data-calendar-task={task.id}
      data-task-details-trigger
      data-task-edit-trigger
      aria-haspopup="dialog"
      aria-expanded={task.id === selectedTaskId}
      onClick={() => onSelect(task)}
    >
      {children}
    </button>
  )
}
