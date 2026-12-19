import { useId, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import type { ExternalEvent } from '@/shared/model/schedule'
import { XIcon } from '@/shared/ui/icon/icons'
import { ProviderLogo } from '@/shared/ui/provider-logo/ProviderLogo'
import { Button } from '@/shared/ui/button/Button'
import { timelineClock, timelineDuration } from './timelineModel'
import { useTaskDialog } from './useTaskDialog'
import styles from './DailyTimeline.module.css'
import panel from './TaskDetailsPanel.module.css'

type Props = {
  event: ExternalEvent
  timezone: string
  date: string
  placement?: { top: number; height: number }
}

export function ImportedEventCard({ event, timezone, date, placement }: Props) {
  const Tag = placement ? 'li' : 'div'
  return (
    <Tag
      className={placement ? styles.slot : styles.inlineEvent}
      data-kind="event"
      data-type="routine"
      data-size={
        placement && placement.height < 12
          ? 'tiny'
          : placement && placement.height >= 62
            ? 'regular'
            : 'compact'
      }
      data-short={(!!placement && placement.height < 26) || undefined}
      style={placement}
    >
      <ImportedEventButton event={event} date={date} timezone={timezone} className={styles.card} />
    </Tag>
  )
}

export function ImportedEventButton({
  event,
  timezone,
  date,
  className,
  children,
}: Omit<Props, 'placement'> & { className: string; children?: ReactNode }) {
  const [open, setOpen] = useState(false)
  const title = event.title || 'Без названия'
  const source = event.provider === 'google' ? 'Google Календарь' : 'Яндекс Календарь'
  const start = event.start_at && Date.parse(event.start_at)
  const end = event.end_at && Date.parse(event.end_at)
  const time =
    typeof start === 'number' && typeof end === 'number'
      ? timelineClock(start, timezone) + '–' + timelineClock(end, timezone)
      : 'Весь день'
  const duration =
    typeof start === 'number' && typeof end === 'number'
      ? timelineDuration(Math.round((end - start) / 60000))
      : ''
  const meta = duration ? time + ' · ' + duration : time
  return (
    <>
      <button
        type="button"
        className={className}
        data-selected={open || undefined}
        data-type="routine"
        data-kind="event"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={[title, meta, source].join('. ')}
        title={title + ' · ' + meta + ' · ' + source}
        data-event-trigger
        onClick={() => setOpen(true)}
      >
        {children ?? (
          <>
            <span className={styles.cardContent}>
              <span className={styles.cardTitle}>{title}</span>
              <span className={styles.cardMeta}>
                {meta}
                <span className={styles.cardType}> · {source}</span>
              </span>
            </span>
          </>
        )}
        <ProviderLogo service={event.provider} size={16} className={styles.sourceLogo} />
      </button>
      {open && (
        <EventDetails
          title={title}
          source={source}
          provider={event.provider}
          time={time}
          duration={duration}
          date={date}
          timezone={timezone}
          busy={event.is_busy}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  )
}

function EventDetails({
  title,
  source,
  provider,
  time,
  duration,
  date,
  timezone,
  busy,
  onClose,
}: {
  title: string
  source: string
  provider: ExternalEvent['provider']
  time: string
  duration: string
  date: string
  timezone: string
  busy: boolean
  onClose: () => void
}) {
  const id = useId()
  const { dialogRef, onKeyDown } = useTaskDialog(
    onClose,
    '[data-event-trigger]',
    '[data-panel-title]',
  )
  const day = new Intl.DateTimeFormat('ru-RU', {
    day: 'numeric',
    month: 'long',
    timeZone: 'UTC',
  }).format(new Date(date))
  return createPortal(
    <dialog
      ref={dialogRef}
      className={panel.dialog}
      data-type="routine"
      aria-modal="true"
      aria-labelledby={id}
      onKeyDown={onKeyDown}
      onCancel={(e) => {
        e.preventDefault()
        onClose()
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className={panel.panel}>
        <header className={panel.header}>
          <div className={panel.tags}>
            <span className={panel.type}>
              <ProviderLogo service={provider} size={16} />
              {source}
            </span>
            <span className={panel.status}>{busy ? 'Время занято' : 'Время свободно'}</span>
          </div>
          <Button variant="ghost" aria-label="Закрыть событие" onClick={onClose}>
            <XIcon size={18} />
          </Button>
        </header>
        <div className={panel.heading}>
          <h2 className={panel.title} id={id} tabIndex={-1} data-panel-title>
            {title}
          </h2>
          <div className={panel.time}>
            <strong>{time}</strong>
            <span>
              {day}
              {duration && ' · ' + duration}
            </span>
          </div>
        </div>
        <dl className={panel.facts}>
          <div>
            <dt>Часовой пояс</dt>
            <dd>{timezone}</dd>
          </div>
        </dl>
        <p className={panel.hint}>
          Чтобы изменить событие, откройте {source} и после правок повторите импорт.
        </p>
      </div>
    </dialog>,
    document.body,
  )
}
