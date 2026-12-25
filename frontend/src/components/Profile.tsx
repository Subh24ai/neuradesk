import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from 'react'
import type { Notify } from '../App'
import { api } from '../lib/api'
import { ROLE_LABEL, isStaff } from '../lib/tickets'
import type { Auth } from '../lib/auth'
import { isPasswordTooLong } from '../lib/errors'
import { longDate, relativeTime } from '../lib/time'
import { Figure } from './admin/Overview'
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

/** What the server knows about this person; the sign-in token only holds their name and role. */
interface Me { team: string | null; joined_at: string }

function NameForm({ auth, onToast, onProfileUpdated, onClose }: Pick<Props, 'auth' | 'onToast' | 'onProfileUpdated'> & { onClose: () => void }) {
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
    onClose()
  }

  return (
    <form onSubmit={save} className="space-y-5 px-5 py-5 sm:px-6">
      <div className="grid gap-5 sm:grid-cols-2">
        {/* eslint-disable-next-line jsx-a11y/no-autofocus */}
        <Field id="first-name" label="First name" autoFocus required maxLength={100} autoComplete="given-name" value={first} onChange={(e) => setFirst(e.target.value)} />
        <Field id="last-name" label="Last name" required maxLength={100} autoComplete="family-name" value={last} onChange={(e) => setLast(e.target.value)} />
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      <div className="flex gap-2">
        <Button type="submit" busy={saving} disabled={!first.trim() || !last.trim() || !changed}>Save name</Button>
        <Button variant="quiet" onClick={onClose}>Cancel</Button>
      </div>
    </form>
  )
}

const ROLE_HINT: Record<string, string> = {
  admin: 'You can answer tickets, and manage people, documents and settings. HR tickets are private once someone has the HR support role.',
  it_support: 'You can see and answer IT tickets.',
  hr_support: 'You can see and answer HR tickets, and approve leave.',
  member: 'You can send requests and see your own tickets.',
}

/** Who this is, at a glance. */
function Card({ auth, me }: { auth: Auth; me: Me | null }) {
  return (
    <div className="on-dark midnight flex flex-wrap items-center gap-x-6 gap-y-4 rounded-2xl px-5 py-6 text-white shadow-lift sm:px-8 sm:py-8">
      <Avatar first={auth.firstName} last={auth.lastName} email={auth.email} className="h-20 w-20 text-2xl" />
      <div className="min-w-0 flex-1 basis-56">
        <h2 className="display break-words text-[26px]">{fullName(auth)}</h2>
        <p className="mt-1 text-white/80">{ROLE_LABEL[auth.role]}{auth.orgName && ` at ${auth.orgName}`}{me?.team && `, ${me.team} team`}</p>
      </div>
      {isStaff(auth.role) && <a href="#/admin/overview" className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-white/30 px-4 text-sm font-semibold hover:bg-white/10"><Icon name="shield" className="h-4 w-4" />Run the helpdesk</a>}
    </div>
  )
}

const fullName = (auth: Auth) => [auth.firstName, auth.lastName].filter(Boolean).join(' ') || auth.email

function MyTickets({ token }: { token: string }) {
  const [by, setBy] = useState<{ total: number; by_status: Record<string, number> } | null>(null)
  useEffect(() => {
    let stopped = false
    api<{ total: number; by_status: Record<string, number> }>('/tickets/summary', token).then((r) => { if (!stopped && r.ok) setBy(r.data) })
    return () => { stopped = true }
  }, [token])
  const n = (status: string) => by?.by_status[status] ?? 0
  const show = (value: number) => (by ? String(value) : '–')
  const waiting = n('awaiting_confirmation')
  return (
    <div role="group" aria-label="Your tickets" className="panel mb-10 mt-5 grid grid-cols-2 overflow-hidden lg:grid-cols-4 [&>*]:border-line [&>*:nth-child(even)]:border-l [&>*:nth-child(n+3)]:border-t lg:[&>*:nth-child(n+2)]:border-l lg:[&>*:nth-child(n+3)]:border-t-0">
      <Figure label="Your tickets" value={show(by?.total ?? 0)} note="Sent so far" href="#/tickets" />
      <Figure label="Needs your OK" value={show(waiting)} urgent={waiting > 0} note={waiting > 0 ? 'Waiting for you' : 'Nothing is waiting'} href="#/tickets/status/action" />
      <Figure label="With support" value={show(n('escalated'))} note="A person has them" href="#/tickets/status/escalated" />
      <Figure label="Resolved" value={show(n('resolved'))} note="Done" href="#/tickets/status/resolved" />
    </div>
  )
}

function Row({ label, children, action }: { label: string; children: ReactNode; action?: ReactNode }) {
  return (
    <div className="grid gap-x-6 gap-y-1 px-5 py-4 sm:grid-cols-[130px_minmax(0,1fr)_auto] sm:px-6">
      <dt className="text-sm font-semibold text-ink-mute sm:pt-0.5">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
      {action && <dd>{action}</dd>}
    </div>
  )
}

function Details({ auth, me, onToast, onProfileUpdated }: Pick<Props, 'auth' | 'onToast' | 'onProfileUpdated'> & { me: Me | null }) {
  const [editing, setEditing] = useState(false)
  const admin = auth.role === 'admin'
  const small = (text: ReactNode) => <span className="block text-sm text-ink-mute">{text}</span>
  return (
    <div className="panel">
      {editing && <NameForm auth={auth} onToast={onToast} onProfileUpdated={onProfileUpdated} onClose={() => setEditing(false)} />}
      <dl className={`divide-y divide-line ${editing ? 'border-t border-line' : ''}`}>
        {!editing && <Row label="Name" action={<Button variant="secondary" small onClick={() => setEditing(true)}>Edit name</Button>}>{fullName(auth)}</Row>}
        <Row label="Email">{auth.email}{small('You sign in with this, so it can’t be changed.')}</Row>
        {auth.orgName && <Row label="Organisation">{auth.orgName}</Row>}
        <Row label="Role">
          {ROLE_LABEL[auth.role]}
          {small(ROLE_HINT[auth.role])}
        </Row>
        <Row label="Team">
          {me?.team ?? (me ? 'None yet' : '–')}
          {small(admin ? <>Teams decide who can use which documents. <a href="#/admin/people" className="link">Change it under People</a></> : 'An admin chooses your team. It decides which documents can answer you.')}
        </Row>
        <Row label="Joined">{me ? longDate(me.joined_at) : '–'}</Row>
      </dl>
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

/** Everyone's own page, the same for members and admins. */
export default function Profile({ auth, onToast, onPasswordChanged, onProfileUpdated, onSignOut }: Props) {
  const [me, setMe] = useState<Me | null>(null)
  useEffect(() => {
    let stopped = false
    api<Me>('/auth/me', auth.token).then((r) => { if (!stopped && r.ok) setMe(r.data) })
    return () => { stopped = true }
  }, [auth.token])

  return (
    <>
      <PageHeader title="My profile" actions={<Button variant="secondary" icon="signOut" onClick={onSignOut}>Sign out</Button>} />
      <Card auth={auth} me={me} />
      <MyTickets token={auth.token} />
      <Section title="Details" description="How the support team sees you.">
        <Details auth={auth} me={me} onToast={onToast} onProfileUpdated={onProfileUpdated} />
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
