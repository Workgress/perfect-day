import { useId, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTaskDialog } from '@/pages/today/useTaskDialog'
import { Button } from '@/shared/ui/button/Button'
import { FormMessage, TextField } from '@/shared/ui/form-field/FormField'
import styles from './SettingsPage.module.css'

type Props = {
  name: string
  disconnect: boolean
  busy: boolean
  error: string
  onSubmit: (login: string, password: string) => void
  onClose: () => void
}

export function CalendarConnectionDialog({
  name,
  disconnect,
  busy,
  error,
  onSubmit,
  onClose,
}: Props) {
  const title = useId()
  const [visible, setVisible] = useState(false)
  const close = () => {
    if (!busy) onClose()
  }
  const { dialogRef, onKeyDown } = useTaskDialog(
    close,
    '#settings-integrations button',
    disconnect ? '[data-cancel]' : '[name="login"]',
  )
  return createPortal(
    <dialog
      ref={dialogRef}
      aria-labelledby={title}
      className={styles.calendarDialog}
      onKeyDown={onKeyDown}
      onCancel={(event) => {
        event.preventDefault()
        close()
      }}
    >
      <form
        autoComplete="off"
        onSubmit={(event) => {
          event.preventDefault()
          event.stopPropagation()
          if (busy) return
          const data = new FormData(event.currentTarget)
          onSubmit(
            String(data.get('login') ?? '').trim(),
            String(data.get('password') ?? '').trim(),
          )
        }}
      >
        <h2 id={title}>{disconnect ? 'Отключить ' + name + '?' : 'Подключить ' + name}</h2>
        {disconnect ? (
          <p>Импортированные события удалятся из приложения. В исходном календаре они останутся.</p>
        ) : (
          <>
            <p>
              Создайте пароль приложения для календаря в Яндекс ID. Обычный пароль от аккаунта не
              подойдёт.
            </p>
            <TextField
              name="login"
              label="Логин Яндекса"
              required
              pattern="[^\s:]+"
              maxLength={255}
              disabled={busy}
              autoCapitalize="none"
              spellCheck={false}
            />
            <TextField
              name="password"
              label="Пароль приложения"
              type={visible ? 'text' : 'password'}
              required
              pattern=".*\S.*"
              autoComplete="off"
              maxLength={256}
              disabled={busy}
            />
            <label>
              <input
                type="checkbox"
                checked={visible}
                onChange={(event) => setVisible(event.target.checked)}
              />{' '}
              Показать пароль
            </label>
          </>
        )}
        {error && <FormMessage>{error}</FormMessage>}
        <div className={styles.calendarConnect}>
          <Button data-cancel variant="secondary" disabled={busy} onClick={close}>
            Отмена
          </Button>
          <Button type="submit" disabled={busy}>
            {disconnect ? (busy ? 'Отключаем…' : 'Отключить') : busy ? 'Подключаем…' : 'Подключить'}
          </Button>
        </div>
      </form>
    </dialog>,
    document.body,
  )
}
