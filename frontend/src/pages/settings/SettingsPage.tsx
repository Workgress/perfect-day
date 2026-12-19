import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { LoginMethods } from './LoginMethods'
import { ThemeSwitcher } from '@/app/theme/ThemeSwitcher'
import { getSettings, type SettingsDocument } from '@/shared/api/settings'
import { apiError } from '@/shared/api/errors'
import { Button } from '@/shared/ui/button/Button'
import { TextField, FormMessage, SelectField } from '@/shared/ui/form-field/FormField'
import { RequiredMark } from '@/shared/ui/form-field/RequiredMark'
import {
  CheckIcon,
  ChevronDownIcon,
  ClockIcon,
  InfoIcon,
  MoonIcon,
  SunIcon,
  XIcon,
} from '@/shared/ui/icon/icons'
import { Toast } from '@/shared/ui/toast/Toast'
import { LoadingState } from '@/shared/ui/loading-state/LoadingState'
import { useSessionStore } from '@/stores/session'
import { taskSessionRequest } from '@/pages/today/taskSessionRequest'
import { daySegments } from './settingsModel'
import { useSettingsForm } from './useSettingsForm'
import { SettingsAsset as Asset } from './SettingsAsset'
import { BiorhythmSettingsRows, NotificationSettingsRows } from './SettingsSections'
import { CalendarConnections } from './CalendarConnections'
import { SettingsBiorhythmSummary } from './SettingsBiorhythmSummary'
import styles from './SettingsPage.module.css'

const CHRONOTYPES = [
  {
    value: 'lark',
    label: 'Жаворонок',
    description: 'Рано просыпаюсь, бодрее утром',
    peak: '08:00–11:00',
    asset: 'sun',
  },
  {
    value: 'dove',
    label: 'Голубь',
    description: 'Ровный ритм в течение дня',
    peak: '09:00–12:00',
    asset: 'zap',
  },
  {
    value: 'owl',
    label: 'Сова',
    description: 'Лучше думается после обеда и вечером',
    peak: '12:00–15:00',
    asset: 'moon',
  },
]
const SECTIONS = [
  { id: 'routine', title: 'Режим дня', asset: 'nav-day' },
  { id: 'notifications', title: 'Уведомления', asset: 'nav-notifications' },
  { id: 'appearance', title: 'Внешний вид', asset: 'nav-appearance' },
  { id: 'biorhythms', title: 'Биоритмы', asset: 'nav-biorhythms' },
  { id: 'integrations', title: 'Интеграции', asset: 'nav-integrations' },
  { id: 'privacy', title: 'Конфиденциальность', asset: 'nav-privacy' },
  { id: 'account', title: 'Аккаунт', asset: 'nav-profile' },
  { id: 'login', title: 'Способы входа', asset: 'nav-privacy' },
]
const DAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
const TIMES = Array.from({ length: 288 }, (_, index) => {
  const minutes = index * 5
  return `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}`
})
function timeOptions(current: string) {
  return [...new Set([...TIMES, current])]
    .filter(Boolean)
    .sort()
    .map((time) => (
      <option key={time} value={time}>
        {time}
      </option>
    ))
}

function LunchField({
  start,
  duration,
  startError,
  durationError,
  onStartChange,
  onDurationChange,
}: {
  start: string
  duration: string
  startError?: string
  durationError?: string
  onStartChange: (value: string) => void
  onDurationChange: (value: string) => void
}) {
  const ref = useRef<HTMLDetailsElement>(null)
  useEffect(() => {
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !ref.current?.contains(event.target) && ref.current)
        ref.current.open = false
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && ref.current?.open) {
        ref.current.open = false
        ref.current.querySelector('summary')?.focus()
      }
    }
    window.document.addEventListener('pointerdown', closeOutside)
    window.document.addEventListener('keydown', closeOnEscape)
    return () => {
      window.document.removeEventListener('pointerdown', closeOutside)
      window.document.removeEventListener('keydown', closeOnEscape)
    }
  }, [])
  return (
    <div className={styles.lunchField}>
      <span className={styles.fieldLabel}>Обед</span>
      <details ref={ref} className={styles.lunch}>
        <summary
          aria-label="Настроить обед"
          className={styles.lunchSummary}
          data-invalid={Boolean(startError || durationError)}
        >
          <ClockIcon size={18} />
          <span>
            {duration === '0' ? (
              'Без обеда'
            ) : (
              <>
                {start} <small>· {duration} мин</small>
              </>
            )}
          </span>
          <ChevronDownIcon size={16} />
        </summary>
        <div className={styles.lunchPanel}>
          <SelectField
            name="lunch_start"
            label="Начало обеда"
            value={start}
            error={startError}
            leadingIcon={<ClockIcon size={18} />}
            onChange={(event) => onStartChange(event.target.value)}
          >
            {timeOptions(start)}
          </SelectField>
          <TextField
            name="lunch_duration_min"
            label="Длительность обеда, мин"
            type="number"
            inputMode="numeric"
            min={0}
            max={180}
            step={1}
            value={duration}
            error={durationError}
            hint="0 минут — без обеда"
            onChange={(event) => onDurationChange(event.target.value)}
          />
        </div>
      </details>
      {startError || durationError ? (
        <p role="alert" className={styles.fieldError}>
          {startError || durationError}
        </p>
      ) : null}
    </div>
  )
}
const required = (label: string) => (
  <>
    {label} <RequiredMark />
  </>
)

export function SettingsPage() {
  const generation = useSessionStore((state) => state.generation)
  const authenticated = useSessionStore((state) => state.status === 'authenticated')
  const query = useQuery({
    queryKey: ['settings', generation],
    queryFn: ({ signal }) => taskSessionRequest(generation, getSettings, signal),
    enabled: authenticated,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    retry: false,
  })
  if (!query.data || query.isError)
    return (
      <>
        <title>Настройки · Идеальный день</title>
        <header className={styles.header}>
          <div>
            <p className={styles.eyebrow}>Режим и внешний вид</p>
            <h1>Настройки</h1>
          </div>
        </header>
        {query.isError ? (
          <div className={styles.loadError}>
            <FormMessage>{apiError(query.error)}</FormMessage>
            <Button onClick={() => void query.refetch()}>Повторить загрузку</Button>
          </div>
        ) : (
          <LoadingState label="Загружаем настройки…" />
        )}
      </>
    )
  return (
    <SettingsForm
      key={`${generation}:${query.data.id}`}
      document={query.data}
      generation={generation}
    />
  )
}

function SettingsForm({
  document,
  generation,
}: {
  document: SettingsDocument
  generation: number
}) {
  const form = useSettingsForm(document, generation)
  const { draft, update, errors } = form
  const [section, setSection] = useState('routine')
  useEffect(() => {
    const hash = window.location.hash
    if (hash === '#settings-login' || hash === '#settings-integrations')
      window.document.getElementById(hash.slice(1))?.scrollIntoView?.()
    const updateSection = () => {
      if (
        window.scrollY > 0 &&
        window.scrollY + window.innerHeight >= window.document.documentElement.scrollHeight - 2
      ) {
        setSection('login')
        return
      }
      const active = SECTIONS.filter((item) => {
        const element = window.document.getElementById(`settings-${item.id}`)
        return element && element.getBoundingClientRect().top <= 100
      }).at(-1)
      setSection(active?.id ?? 'routine')
    }
    window.addEventListener('scroll', updateSection, { passive: true })
    return () => window.removeEventListener('scroll', updateSection)
  }, [])
  const zones = [...new Set([draft.timezone, 'UTC', ...Intl.supportedValuesOf('timeZone')])].sort()
  const segments = daySegments(draft)
  const sleepMinutes = segments
    .filter((part) => part.kind === 'sleep')
    .reduce((total, part) => total + part.to - part.from, 0)
  const workMinutes = segments
    .filter((part) => part.kind === 'work')
    .reduce((total, part) => total + part.to - part.from, 0)
  const hours = (minutes: number) =>
    `${new Intl.NumberFormat('ru', { maximumFractionDigits: 1 }).format(minutes / 60)} ч`
  const timeField = (
    key: 'sleep_time' | 'wake_time' | 'work_start' | 'work_end' | 'lunch_start',
    label: string,
  ) => (
    <div className={styles.timeField} key={key}>
      <SelectField
        name={key}
        label={label}
        required
        value={draft[key]}
        error={errors[key]}
        onChange={(event) => update(key, event.target.value)}
        leadingIcon={
          key === 'sleep_time' ? (
            <MoonIcon size={18} />
          ) : key === 'wake_time' ? (
            <SunIcon size={18} />
          ) : (
            <ClockIcon size={18} />
          )
        }
      >
        {timeOptions(draft[key])}
      </SelectField>
    </div>
  )
  return (
    <>
      <title>Настройки · Идеальный день</title>
      <header className={styles.header}>
        <div>
          <p className={styles.eyebrow}>Режим и внешний вид</p>
          <h1>Настройки</h1>
        </div>
        <div
          className={styles.saveStatus}
          role="status"
          aria-live="polite"
          data-error={Boolean(form.error)}
        >
          {form.pending ? (
            <LoadingState className={styles.saving} label="Сохраняем изменения…" />
          ) : (
            <>
              {!form.dirty && !form.error ? (
                <Asset name="saved-check" className={styles.check} />
              ) : null}
              {form.error
                ? 'Изменения не сохранены'
                : form.dirty
                  ? 'Есть несохранённые изменения'
                  : 'Изменения сохраняются автоматически'}
            </>
          )}
        </div>
      </header>
      <div className={styles.layout}>
        <nav className={styles.nav} aria-label="Разделы настроек">
          {SECTIONS.map((item) => (
            <a
              key={item.id}
              href={`#settings-${item.id}`}
              aria-current={section === item.id ? 'location' : undefined}
              onClick={() => setSection(item.id)}
            >
              <Asset name={item.asset} />
              {item.title}
            </a>
          ))}
        </nav>
        <div className={styles.content}>
          <form
            aria-label="Настройки"
            noValidate
            onBlur={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget)) form.save()
            }}
            onSubmit={(event) => {
              event.preventDefault()
              form.save()
            }}
          >
            {form.error ? (
              <div className={styles.saveError}>
                <FormMessage>{form.error}</FormMessage>
                <Button
                  variant="secondary"
                  size="s"
                  disabled={form.pending || Object.keys(errors).length > 0}
                  onClick={form.save}
                >
                  Повторить сохранение
                </Button>
              </div>
            ) : null}
            <section
              id="settings-routine"
              className={styles.section}
              aria-labelledby="settings-routine-title"
            >
              <div className={styles.sectionHeading}>
                <h2 id="settings-routine-title">Режим дня</h2>
                <p>Задачи распределяются только внутри рабочего окна</p>
              </div>
              <div className={styles.sectionHeading}>
                <h3>Хронотип</h3>
                <p>Сдвигает окна внутри дня: у совы они на 4 часа позже, чем у жаворонка</p>
              </div>
              <fieldset className={styles.chronotypes}>
                <legend className="visually-hidden">Хронотип</legend>
                {CHRONOTYPES.map((item) => (
                  <label key={item.value} className={styles.chronotype}>
                    <input
                      type="radio"
                      name="chronotype"
                      value={item.value}
                      checked={draft.chronotype === item.value}
                      onChange={() => update('chronotype', item.value)}
                    />
                    <span className={styles.chronotypeTop}>
                      <Asset name={`chronotype-${item.asset}`} />
                      <span className={styles.radio}>
                        <Asset
                          name={draft.chronotype === item.value ? 'radio-selected' : 'radio'}
                          className={styles.radioShape}
                        />
                        {draft.chronotype === item.value ? (
                          <Asset name="radio-dot" className={styles.radioDot} />
                        ) : null}
                      </span>
                    </span>
                    <span className={styles.chronotypeLabel}>{item.label}</span>
                    <span className={styles.chronotypeDescription}>{item.description}</span>
                    <span className={styles.badge}>Пик {item.peak}</span>
                  </label>
                ))}
              </fieldset>
              {errors.chronotype ? <FormMessage>{errors.chronotype}</FormMessage> : null}
              <p className={styles.chronotypeTest}>
                <InfoIcon size={14} />
                <span>Не уверены в своём хронотипе?</span>
                <a
                  href="https://www.psychologies.ru/tests/test/744456/"
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  Пройти тест
                </a>
              </p>
              <div className={`${styles.sectionHeading} ${styles.routineDivider}`}>
                <h3>Сон и рабочие часы</h3>
              </div>
              <div className={styles.times}>
                {timeField('sleep_time', 'Отбой')}
                {timeField('wake_time', 'Подъём')}
                {timeField('work_start', 'Начало работы')}
                {timeField('work_end', 'Конец работы')}
                <LunchField
                  start={draft.lunch_start}
                  duration={draft.lunch_duration_min}
                  startError={errors.lunch_start}
                  durationError={errors.lunch_duration_min}
                  onStartChange={(value) => update('lunch_start', value)}
                  onDurationChange={(value) => update('lunch_duration_min', value)}
                />
              </div>
              {segments.length ? (
                <div className={styles.dayPreview}>
                  <div className={styles.dayBar} aria-label="Распорядок суток">
                    {segments.map((part) => (
                      <span
                        key={part.from}
                        data-kind={part.kind}
                        style={{ flexGrow: part.to - part.from }}
                        title={`${part.label} · ${hours(part.to - part.from)}`}
                      >
                        {part.to - part.from >= 120
                          ? `${part.label}${part.kind === 'work' ? ` · ${hours(part.to - part.from)}` : ''}`
                          : ''}
                      </span>
                    ))}
                  </div>
                  <div className={styles.dayTicks} aria-hidden="true">
                    {['00', '06', '12', '18', '24'].map((tick) => (
                      <span key={tick}>{tick}</span>
                    ))}
                  </div>
                  <p>
                    Сон {hours(sleepMinutes)} ({draft.sleep_time}–{draft.wake_time}) · рабочее окно{' '}
                    {hours(workMinutes)}
                  </p>
                </div>
              ) : null}
              <fieldset className={styles.workDays}>
                <legend>Рабочие дни</legend>
                <div>
                  {DAYS.map((day, index) => (
                    <label key={day} className={styles.dayChoice}>
                      <input
                        type="checkbox"
                        checked={draft.work_days.includes(index + 1)}
                        onChange={(event) =>
                          update(
                            'work_days',
                            event.target.checked
                              ? [...draft.work_days, index + 1].sort()
                              : draft.work_days.filter((value) => value !== index + 1),
                          )
                        }
                      />
                      <span>{day}</span>
                    </label>
                  ))}
                </div>
                {!draft.work_days.length ? (
                  <p className={styles.hint}>
                    Рабочие дни отключены — задачи автоматически не распределяются.
                  </p>
                ) : null}
              </fieldset>
            </section>
            <section
              id="settings-notifications"
              className={styles.section}
              aria-labelledby="settings-notifications-title"
            >
              <div className={styles.sectionHeading}>
                <h2 id="settings-notifications-title">Уведомления</h2>
              </div>
              <NotificationSettingsRows
                breakAfter={draft.short_break_after_min}
                sleepTime={draft.sleep_time}
                wakeTime={draft.wake_time}
              />
            </section>
            <section
              id="settings-appearance"
              className={styles.section}
              aria-labelledby="settings-appearance-title"
            >
              <div className={styles.sectionHeading}>
                <h2 id="settings-appearance-title">Внешний вид</h2>
                <p>Тема оформления приложения</p>
              </div>
              <ThemeSwitcher />
            </section>
            <section
              id="settings-biorhythms"
              className={styles.section}
              aria-labelledby="settings-biorhythms-title"
            >
              <div className={styles.sectionHeading}>
                <h2 id="settings-biorhythms-title">Биоритмы</h2>
                <p>
                  Три цикла считаются от даты рождения и определяют, какие задачи ставить в какие
                  дни
                </p>
              </div>
              <div className={styles.biorhythmBirth}>
                <TextField
                  name="birth_date"
                  label="Дата рождения"
                  type="date"
                  min="1900-01-01"
                  required
                  value={draft.birth_date}
                  error={errors.birth_date}
                  onChange={(event) => update('birth_date', event.target.value)}
                />
                <SettingsBiorhythmSummary
                  birthDate={draft.birth_date}
                  birthTime={draft.birth_time}
                />
              </div>
              <BiorhythmSettingsRows />
            </section>
            <section
              id="settings-integrations"
              className={`${styles.section} ${styles.integrationsSection}`}
              aria-labelledby="settings-integrations-title"
            >
              <div className={styles.sectionHeading}>
                <h2 id="settings-integrations-title">Календари</h2>
                <p>Подключите календарь, чтобы учитывать занятость при планировании дня.</p>
              </div>
              <CalendarConnections generation={generation} unsaved={form.dirty || form.pending} />
            </section>
            <section
              id="settings-privacy"
              className={styles.dataSection}
              aria-label="Конфиденциальность"
            >
              <Asset name="data-shield" className={styles.shieldAsset} />
              <p>
                Дата рождения используется для расчёта биоритмов. Личные данные и часовой пояс можно
                изменить в разделе «Аккаунт».
              </p>
              <Button
                variant="secondary"
                size="s"
                onClick={() => {
                  window.document
                    .getElementById('settings-account')
                    ?.scrollIntoView({ block: 'start' })
                  setSection('account')
                }}
              >
                Управление данными
              </Button>
            </section>
            <section
              id="settings-account"
              className={styles.section}
              aria-labelledby="settings-account-title"
            >
              <div className={styles.sectionHeading}>
                <h2 id="settings-account-title">Аккаунт</h2>
                <p>Личные данные и часовой пояс для расчёта вашего дня</p>
              </div>
              <div className={styles.twoColumns}>
                {' '}
                <TextField
                  name="birth_time"
                  label="Время рождения"
                  type="time"
                  step={60}
                  value={draft.birth_time}
                  error={errors.birth_time}
                  hint="Если время неизвестно, оставьте поле пустым"
                  onChange={(event) => update('birth_time', event.target.value)}
                />
                <TextField
                  name="display_name"
                  label="Имя"
                  autoComplete="name"
                  maxLength={100}
                  value={draft.display_name}
                  error={errors.display_name}
                  onChange={(event) => update('display_name', event.target.value)}
                />
                <SelectField
                  name="timezone"
                  label={required('Часовой пояс')}
                  value={draft.timezone}
                  required
                  error={errors.timezone}
                  onChange={(event) => update('timezone', event.target.value)}
                >
                  {zones.map((zone) => (
                    <option key={zone} value={zone}>
                      {zone}
                    </option>
                  ))}
                </SelectField>
              </div>
            </section>
            <div className={styles.formFooter}>
              <p>
                {form.error
                  ? 'Изменения не сохранены. Повторите попытку.'
                  : form.dirty && Object.keys(errors).length
                    ? 'Исправьте значения — изменения сохранятся автоматически.'
                    : form.dirty
                      ? 'Изменения будут сохранены автоматически.'
                      : 'Все изменения сохранены.'}
              </p>
              {form.dirty ? (
                <Button
                  type="submit"
                  variant="secondary"
                  size="s"
                  disabled={form.pending || Object.keys(errors).length > 0}
                >
                  {form.pending ? 'Сохраняем…' : 'Сохранить сейчас'}
                </Button>
              ) : null}
            </div>
          </form>
          <LoginMethods generation={generation} unsaved={form.dirty || form.pending} />
        </div>
      </div>
      {form.notice ? (
        <Toast key={form.notice.id} className={styles.toast} onDismiss={form.dismiss}>
          <span data-error={form.notice.error}>
            {form.notice.error ? <XIcon size={18} /> : <CheckIcon size={18} />}
          </span>
          <span>{form.notice.text}</span>
          <Button variant="ghost" size="s" aria-label="Закрыть уведомление" onClick={form.dismiss}>
            <XIcon size={16} />
          </Button>
        </Toast>
      ) : null}
    </>
  )
}
