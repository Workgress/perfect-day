import googleLogo from '@/shared/assets/providers/google.svg'
import yandexLogo from '@/shared/assets/providers/yandex.svg'
import vkLogo from '@/shared/assets/providers/vk.svg'
import styles from './ProviderLogo.module.css'

const logos = {
  google: googleLogo,
  yandex: yandexLogo,
  vk: vkLogo,
}

export function ProviderLogo({
  service,
  size = 18,
  className,
}: {
  service: keyof typeof logos
  size?: number
  className?: string
}) {
  return (
    <img
      className={[styles.logo, className].filter(Boolean).join(' ')}
      src={logos[service]}
      alt=""
      width={size}
      height={size}
      data-provider-logo={service}
      draggable={false}
    />
  )
}
