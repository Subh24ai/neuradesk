import { useCallback, useEffect, useState, type FormEvent } from 'react'
import type { Notify } from '../App'
import { api } from '../lib/api'
import type { Auth } from '../lib/auth'
import { isPasswordTooLong } from '../lib/errors'
import { relativeTime } from '../lib/time'
import { Avatar, Button, ConfirmButton, Field, Icon, Loading, Notice, PageHeader, PasswordField, Section } from './ui'

interface Props {
  auth: Auth
  onToast: Notify
  onPasswordChanged: (newToken: string) => void
  onProfileUpdated: (firstName: string, lastName: string) => void
  onSignOut: () => void
}

interface ActiveSession {
  jti: string
  created_at: string
  expires_at: string
  is_current: boolean
  user_agent: string | null
  ip_address: string | null
}

/** "Chrome on macOS" from a User-Agent string (display only). */
export function describeDevice(ua: string | null): { label: string; mobile: boolean } {
  if (!ua) return { label: 'Unknown device', mobile: false }
  const browser =
    /Edg\//.test(ua) ? 'Edge'
    : /OPR\//.test(ua) ? 'Opera'
    : /Firefox\//.test(ua) ? 'Firefox'
    : /Chrome\//.test(ua) ? 'Chrome'
    : /Safari\//.test(ua) ? 'Safari'
    : null
  const os =
    /iPhone/.test(ua) ? 'iPhone'
    : /iPad/.test(ua) ? 'iPad'
    : /Android/.test(ua) ? 'Android'
    : /Mac OS X|Macintosh/.test(ua) ? 'macOS'
    : /Windows/.test(ua) ? 'Windows'
    : /Linux/.test(ua) ? 'Linux'
    : null
  const mobile = /iPhone|Android|Mobile/.test(ua)
  if (browser && os) return { label: `${browser} on ${os}`, mobile }
  return { label: browser ?? os ?? 'Unknown device', mobile }
}

function strengthOf(pw: string): 0 | 1 | 2 | 3 | 4 {
  if (!pw) return 0
  let s = 0
  if (pw.length >= 8) s++
  if (pw.length >= 12) s++
  if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) s++
  if (/[0-9]/.test(pw)) s++
  if (/[^A-Za-z0-9]/.test(pw)) s++
  return Math.min(4, s) as 0 | 1 | 2 | 3 | 4
}

function Profile({ auth, onToast, onProfileUpdated }: Pick<Props, 'auth' | 'onToast' | 'onProfileUpdated'>) {
  const [editing, setEditing] = useState(false)
  const [first, setFirst] = useState(auth.firstName)
  const [last, setLast] = useState(auth.lastName)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const changed = first.trim() !== auth.firstName || last.trim() !== auth.lastName

  async function save(e: FormEvent) {
    e.preventDefault()
    setSaving(true)
    setError(null)
    const r = await api<{ first_name: string; last_name: string }>('/auth/me', auth.token, {
      method: 'PATCH', json: { first_name: first.trim(), last_name: last.trim() }, fallback: 'Your name could not be saved.',
    })
    setSaving(false)
    if (!r.ok) { setError(r.error); return }
    onProfileUpdated(r.data.first_name, r.data.last_name)
    onToast('Name saved.', 'success')
    setEditing(false)
  }

  return (
    <div className="panel p-5 sm:p-6">
      {editing ? (
        <form onSubmit={save} className="space-y-5">
          <div className="grid gap-5 sm:grid-cols-2">
            {/* eslint-disable-next-line jsx-a11y/no-autofocus */}
            <Field id="first-name" label="First name" autoFocus required maxLength={100} autoComplete="given-name" value={first} onChange={(e) => setFirst(e.target.value)} />
            <Field id="last-name" label="Last name" required maxLength={100} autoComplete="family-name" value={last} onChange={(e) => setLast(e.target.value)} />
          </div>
          {error && <Notice tone="error">{error}</Notice>}
          <div className="flex gap-2">
            <Button type="submit" busy={saving} disabled={!first.trim() || !last.trim() || !changed}>Save name</Button>
            <Button variant="quiet" onClick={() => { setEditing(false); setError(null) }}>Cancel</Button>
          </div>
        </form>
      ) : (
        <div className="flex flex-wrap items-center gap-4">
          <Avatar first={auth.firstName} last={auth.lastName} email={auth.email} className="h-16 w-16 text-xl" />
          <div className="min-w-0 flex-1 basis-48">
            <p className="heading truncate text-xl">{[auth.firstName, auth.lastName].filter(Boolean).join(' ') || auth.email}</p>
            <p className="text-ink-mute">{auth.role === 'admin' ? 'Admin' : 'Member'}{auth.orgName && ` at ${auth.orgName}`}</p>
          </div>
          <Button variant="secondary" small onClick={() => { setFirst(auth.firstName); setLast(auth.lastName); setEditing(true) }}>Edit name</Button>
        </div>
      )}
      <div className="mt-6 border-t border-line pt-5">
        <p className="text-sm font-semibold">Email</p>
        <p className="mt-0.5 break-all">{auth.email}</p>
        <p className="mt-1 text-sm text-ink-mute">You sign in with this, so it can’t be changed here. Ask an admin.</p>
      </div>
    </div>
  )
}

const STRENGTH = [
  { label: '', bar: '' }, { label: 'Weak', bar: 'bg-danger-600' }, { label: 'Fair', bar: 'bg-brass-400' },
  { label: 'Good', bar: 'bg-done-600' }, { label: 'Strong', bar: 'bg-done-600' },
]

function Password({ auth, onToast, onPasswordChanged }: Pick<Props, 'auth' | 'onToast' | 'onPasswordChanged'>) {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const rules = [
    { ok: next.length >= 8 && !isPasswordTooLong(next), label: 'Between 8 and 72 characters' },
    { ok: next.length > 0 && next !== current, label: 'Different from your current one' },
    { ok: confirm.length > 0 && confirm === next, label: 'Typed the same twice' },
  ]
  const valid = current.length > 0 && rules.every((r) => r.ok)
  const strength = strengthOf(next)

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!valid) return
    setSaving(true)
    setError(null)
    const r = await api<{ access_token: string; other_sessions_signed_out?: number }>('/auth/change-password', auth.token, {
      method: 'POST', json: { current_password: current, new_password: next }, fallback: 'Your password could not be changed.',
    })
    setSaving(false)
    if (!r.ok) { setError(r.error); return }
    setCurrent(''); setNext(''); setConfirm('')
    const n = r.data.other_sessions_signed_out ?? 0
    onToast(n > 0 ? `Password changed, and ${n} other ${n === 1 ? 'device was' : 'devices were'} signed out.` : 'Password changed.', 'success')
    onPasswordChanged(r.data.access_token)
  }

  return (
    <form onSubmit={submit} className="panel space-y-5 p-5 sm:p-6">
      {/* Lets password managers know whose password this is. */}
      <input type="text" name="username" autoComplete="username" value={auth.email} readOnly hidden />
      <PasswordField id="current-password" label="Current password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" />
      <div className="grid gap-5 sm:grid-cols-2">
        <div>
          <PasswordField id="new-password" label="New password" value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" />
          {next && (
            <div className="mt-2.5 flex items-center gap-3" aria-live="polite">
              <span className="flex flex-1 gap-1" aria-hidden="true">{[1, 2, 3, 4].map((l) => <span key={l} className={`h-1.5 flex-1 rounded-full ${l <= strength ? STRENGTH[strength].bar : 'bg-mist-deep'}`} />)}</span>
              <span className="text-sm font-semibold text-ink-soft"><span className="sr-only">Password strength: </span>{STRENGTH[strength].label}</span>
            </div>
          )}
        </div>
        <PasswordField id="confirm-password" label="New password again" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" />
      </div>
      <ul className="space-y-1.5 text-sm" aria-label="What the new password needs">
        {rules.map((r) => (
          <li key={r.label} className={`flex items-center gap-2 ${r.ok ? 'font-medium text-done-700' : 'text-ink-mute'}`}>
            {r.ok ? <Icon name="check" className="h-4 w-4" weight={2.4} /> : <span className="mx-[5px] h-1.5 w-1.5 rounded-full bg-line-strong" aria-hidden="true" />}
            {r.label}{r.ok && <span className="sr-only">: done</span>}
          </li>
        ))}
      </ul>
      {error && <Notice tone="error">{error}</Notice>}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <Button type="submit" busy={saving} disabled={!valid}>Change password</Button>
        <p className="text-sm text-ink-mute">This signs you out everywhere else.</p>
      </div>
    </form>
  )
}

function Sessions({ token, onToast }: { token: string; onToast: Notify }) {
  const [sessions, setSessions] = useState<ActiveSession[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  const load = useCallback(async () => {
    const r = await api<{ sessions: ActiveSession[] }>('/auth/sessions', token)
    if (r.ok) { setSessions(r.data.sessions); setError(null) } else setError(r.error)
  }, [token])
  useEffect(() => { load() }, [load])

  async function end(jti: string | null) {
    setBusy(jti ?? 'all')
    const r = await api(jti ? `/auth/sessions/${jti}` : '/auth/sessions', token, { method: 'DELETE', fallback: 'That device could not be signed out.' })
    if (r.ok) { onToast(jti ? 'Signed out on that device.' : 'Signed out on all other devices.', 'success'); await load() } else onToast(r.error, 'error')
    setBusy(null)
  }

  if (!sessions) return error ? <Notice tone="error" action={<Button variant="secondary" small onClick={load}>Try again</Button>}>{error}</Notice> : <Loading rows={2} />
  const ordered = [...sessions].sort((a, b) => Number(b.is_current) - Number(a.is_current))
  const others = ordered.filter((s) => !s.is_current).length
  return (
    <div className="panel overflow-hidden">
      <ul className="divide-y divide-line">
        {ordered.map((s) => {
          const device = describeDevice(s.user_agent)
          return (
            <li key={s.jti} className="flex items-center gap-4 px-5 py-4 sm:px-6">
              <Icon name={device.mobile ? 'phone' : 'desktop'} className="h-6 w-6 text-ink-soft" />
              <div className="min-w-0 flex-1">
                <p className="font-semibold">{device.label}</p>
                <p className="text-sm text-ink-mute">Signed in {relativeTime(s.created_at)}{s.ip_address && ` from ${s.ip_address}`}</p>
              </div>
              {s.is_current
                ? <span className="text-sm font-semibold text-brand-700">This device</span>
                : <Button variant="secondary" small busy={busy === s.jti} disabled={busy !== null} onClick={() => end(s.jti)}>Sign out</Button>}
            </li>
          )
        })}
      </ul>
      {others > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line bg-mist/60 px-5 py-4 sm:px-6">
          <p className="text-sm text-ink-mute">See one you don’t know? Sign it out, then change your password.</p>
          <ConfirmButton label="Sign out everywhere else" question={`Sign out ${others} other ${others === 1 ? 'device' : 'devices'}?`} confirmLabel="Sign out" busy={busy === 'all'} onConfirm={() => end(null)} />
        </div>
      )}
    </div>
  )
}

export default function AccountSettings({ auth, onToast, onPasswordChanged, onProfileUpdated, onSignOut }: Props) {
  return (
    <>
      <PageHeader title="Account" actions={<Button variant="secondary" icon="signOut" onClick={onSignOut}>Sign out</Button>}>
        Your name, your password and where you’re signed in.
      </PageHeader>
      <Section title="Profile" description="How the support team sees you.">
        <Profile auth={auth} onToast={onToast} onProfileUpdated={onProfileUpdated} />
      </Section>
      <Section title="Password" description="Use one you don’t use anywhere else.">
        <Password auth={auth} onToast={onToast} onPasswordChanged={onPasswordChanged} />
      </Section>
      <Section title="Devices" description="Where your account is signed in now.">
        <Sessions token={auth.token} onToast={onToast} />
      </Section>
    </>
  )
}
