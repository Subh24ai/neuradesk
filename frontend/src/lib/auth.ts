// The signed-in person, kept in localStorage between visits.

export interface Auth {
  token: string
  userId: string
  email: string
  orgName: string
  role: string
  firstName: string
  lastName: string
}

const KEY = 'nd_auth'

/** Read a token's contents. Tokens use the URL-safe alphabet, which atob() can't read. */
export function readToken(token: string): Record<string, unknown> {
  const raw = atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))
  return JSON.parse(new TextDecoder().decode(Uint8Array.from(raw, (c) => c.charCodeAt(0))))
}

export function authFromToken(token: string): Auth {
  const p = readToken(token) as Record<string, string | undefined>
  return {
    token,
    userId: p.sub ?? '',
    email: p.email ?? '',
    orgName: p.org_name ?? '',
    role: p.role ?? 'member',
    firstName: p.first_name ?? '',
    lastName: p.last_name ?? '',
  }
}

/** Minutes until the token expires (negative once it has). */
export function minutesLeft(token: string): number {
  return (Number(readToken(token).exp) * 1000 - Date.now()) / 60_000
}

/** The saved sign-in, or null if there is none, it expired, or it is damaged. */
export function loadAuth(): Auth | null {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? 'null') as Auth | null
    if (saved?.token && saved.email && minutesLeft(saved.token) > 0) return saved
  } catch { /* damaged or unavailable: sign in again */ }
  clearAuth()
  return null
}

export function saveAuth(auth: Auth): void {
  try { localStorage.setItem(KEY, JSON.stringify(auth)) } catch { /* storage unavailable */ }
}

export function clearAuth(): void {
  try { localStorage.removeItem(KEY) } catch { /* storage unavailable */ }
}
