import type { CSSProperties } from 'react'
import styles from './SettingsPage.module.css'

const ASSETS = import.meta.glob<string>('../../shared/assets/settings/*.svg', {
  eager: true,
  query: '?url',
  import: 'default',
})

export function SettingsAsset({ name, className = '' }: { name: string; className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={`${styles.asset} ${className}`}
      style={
        {
          '--asset': `url("${ASSETS[`../../shared/assets/settings/${name}.svg`]}")`,
        } as CSSProperties
      }
    />
  )
}
