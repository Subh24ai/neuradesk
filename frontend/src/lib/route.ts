import { useSyncExternalStore } from 'react'

// Every page has its own address (after the #), so reload, Back and bookmarks work.
//   #/                      new request
//   #/request/<id>          a request being handled, live
//   #/tickets               my tickets     #/tickets/status/<filter>   #/tickets/<id>
//   #/admin/<section>       admin          #/admin/tickets/<filter>
//   #/profile               my profile     (#/account still works)

const subscribe = (cb: () => void) => {
  window.addEventListener('hashchange', cb)
  return () => window.removeEventListener('hashchange', cb)
}

/** The current address, split: "#/admin/people" is ['admin', 'people']. */
export function useRoute(): string[] {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash)
  return hash.replace(/^#\/?/, '').split('/').filter(Boolean)
}

export function go(path: string): void {
  window.location.hash = path
}
