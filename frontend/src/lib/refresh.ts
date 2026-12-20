import { useEffect, useRef } from 'react'

/** Run `fn` every `ms` while the page is visible, and when the person returns to it. `null` stops. */
export function useRefresh(fn: () => void, ms: number | null) {
  const latest = useRef(fn)
  latest.current = fn
  useEffect(() => {
    if (ms === null) return
    const run = () => { if (!document.hidden) latest.current() }
    const id = setInterval(run, ms)
    window.addEventListener('focus', run)
    return () => { clearInterval(id); window.removeEventListener('focus', run) }
  }, [ms])
}

/** How often a ticket that waits for the support team is looked up again. */
export const PERSON_REFRESH_MS = 15_000
