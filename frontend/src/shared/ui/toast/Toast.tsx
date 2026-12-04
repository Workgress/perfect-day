import { useEffect, useEffectEvent, useRef, useState, type ReactNode } from 'react'

export const TOAST_DURATION_MS = 6000

export function Toast({
  children,
  className,
  onDismiss,
}: {
  children: ReactNode
  className?: string
  onDismiss: () => void
}) {
  const [hovered, setHovered] = useState(false)
  const [focused, setFocused] = useState(false)
  const [hidden, setHidden] = useState(document.hidden)
  const remaining = useRef(TOAST_DURATION_MS)
  const dismiss = useEffectEvent(onDismiss)

  useEffect(() => {
    const updateVisibility = () => setHidden(document.hidden)
    document.addEventListener('visibilitychange', updateVisibility)
    return () => document.removeEventListener('visibilitychange', updateVisibility)
  }, [])

  useEffect(() => {
    if (hovered || focused || hidden) return
    const started = Date.now()
    const timer = window.setTimeout(() => dismiss(), remaining.current)
    return () => {
      window.clearTimeout(timer)
      remaining.current = Math.max(0, remaining.current - (Date.now() - started))
    }
  }, [hovered, focused, hidden])

  return (
    <div
      className={className}
      role="status"
      onPointerEnter={(event) => {
        if (event.pointerType !== 'touch') setHovered(true)
      }}
      onPointerLeave={() => setHovered(false)}
      onPointerCancel={() => setHovered(false)}
      onFocusCapture={() => setFocused(true)}
      onBlurCapture={(event) => {
        if (
          !(event.relatedTarget instanceof Node) ||
          !event.currentTarget.contains(event.relatedTarget)
        )
          setFocused(false)
      }}
    >
      {children}
    </div>
  )
}
