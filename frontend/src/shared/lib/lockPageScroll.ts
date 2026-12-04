type ScrollLock = {
  owners: Set<symbol>
  overflow: { name: string; value: string; priority: string }[]
}

const locks = new WeakMap<HTMLElement, ScrollLock>()
const overflowProperties = ['overflow', 'overflow-x', 'overflow-y']

/** Each modal owns a lock; only the last release restores the original inline styles. */
export function lockPageScroll() {
  const body = document.body
  let lock = locks.get(body)
  if (!lock) {
    lock = {
      owners: new Set(),
      overflow: Array.from(body.style)
        .filter((name) => overflowProperties.includes(name))
        .map((name) => ({
          name,
          value: body.style.getPropertyValue(name),
          priority: body.style.getPropertyPriority(name),
        })),
    }
    locks.set(body, lock)
    body.style.setProperty('overflow', 'hidden')
  }
  const owner = Symbol('modal-scroll-lock')
  lock.owners.add(owner)
  const current = lock
  return () => {
    if (!current.owners.delete(owner) || current.owners.size) return
    for (const name of overflowProperties) body.style.removeProperty(name)
    for (const { name, value, priority } of current.overflow)
      body.style.setProperty(name, value, priority)
    locks.delete(body)
  }
}
