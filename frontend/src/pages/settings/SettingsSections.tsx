import { useId } from 'react'
import { Toggle } from '@/shared/ui/toggle/Toggle'
import { Button } from '@/shared/ui/button/Button'
import { SettingsAsset } from './SettingsAsset'
import styles from './SettingsPage.module.css'

function SettingsToggleRow({
  title,
  description,
  checked = true,
}: {
  title: string
  description: string
  checked?: boolean
}) {
  const id = useId()
  return (
    <div className={styles.toggleRow}>
      <div className={styles.toggleText}>
        <p id={`${id}-label`}>{title}</p>
        <p id={`${id}-hint`}>{description}</p>
      </div>
      <Toggle
        checked={checked}
        disabled
        onCheckedChange={() => {}}
        aria-labelledby={`${id}-label`}
        aria-describedby={`${id}-hint`}
        title="Изменение этой настройки пока недоступно"
        className={styles.settingsToggle}
      />
    </div>
  )
}

export function BiorhythmSettingsRows() {
  return (
    <div className={styles.toggleRows}>
      <SettingsToggleRow
        title="Учитывать биоритмы при планировании"
        description="Интеллектуальные задачи — на подъём интеллектуального цикла, спорт — физического, общение и творчество — эмоционального"
      />
      <SettingsToggleRow
        title="Облегчать план в критические дни"
        description="Учитывать отметки у нуля при подборе задач и перерывов."
      />
      <SettingsToggleRow
        title="Отдых в двойные и тройные дни"
        description="Добавляем 1–2 блока отдыха по 30 минут"
      />
    </div>
  )
}

export function NotificationSettingsRows({
  breakAfter,
  sleepTime,
  wakeTime,
}: {
  breakAfter: string
  sleepTime: string
  wakeTime: string
}) {
  return (
    <div className={`${styles.toggleRows} ${styles.notificationRows}`}>
      <SettingsToggleRow title="Начало задачи" description="За 5 минут до старта" />
      <SettingsToggleRow
        title="Подсказки о перерывах"
        description={`После ${breakAfter} минут фокуса`}
      />
      <SettingsToggleRow
        title="Подготовка ко сну"
        description="За 60 минут до отбоя"
        checked={false}
      />
      <SettingsToggleRow title="Итог дня" description="В 21:00 — что сделано и что перенесено" />
      <SettingsToggleRow
        title="Критические дни"
        description="Накануне в 20:00 — что изменится в плане и почему"
      />
      <SettingsToggleRow
        title="Глубокий спад цикла"
        description="Утром, если цикл ниже −50 %: что облегчить"
      />
      <SettingsToggleRow
        title="Каналы и тихие часы"
        description={`В приложении и push · тихо с ${sleepTime} до ${wakeTime}`}
      />
    </div>
  )
}

export function CalendarConnections() {
  return (
    <div className={styles.calendarConnections}>
      {['Google Календарь', 'Яндекс Календарь', 'Apple Календарь (iCloud)'].map((name) => (
        <div key={name} className={styles.calendarConnection}>
          <div className={styles.calendarIcon}>
            <SettingsAsset name="calendar-provider" className={styles.providerAsset} />
          </div>
          <div className={styles.calendarText}>
            <p>{name}</p>
            <p>Не подключён</p>
          </div>
          <Button
            variant="secondary"
            size="s"
            disabled
            title="Подключение календарей пока недоступно"
            className={styles.calendarConnect}
            aria-label={`Подключить ${name}`}
          >
            Подключить
          </Button>
        </div>
      ))}
    </div>
  )
}
