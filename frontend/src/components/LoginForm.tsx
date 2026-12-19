import { useEffect, useId, useRef, useState, type FormEvent, type InputHTMLAttributes, type ReactNode } from 'react'
import { api } from '../lib/api'
import { PASSWORD_TOO_LONG, isPasswordTooLong } from '../lib/errors'
import { Icon, Notice, Spinner, type IconName } from './ui'

interface Props {
  onLogin: (token: string) => void
  /** Why the person was signed out, shown once. */
  notice?: string | null
}

type Tab = 'login' | 'register'
type Step = 'details' | 'verify' | 'forgot' | 'reset'
type OrgMode = 'create' | 'join'

const RESEND_WAIT = 60

const PERSONAL_DOMAINS = new Set([
  'gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com', 'live.com', 'icloud.com', 'me.com', 'mac.com', 'aol.com',
  'protonmail.com', 'proton.me', 'ymail.com', 'msn.com', 'mail.com', 'gmx.com', 'zoho.com', 'yandex.com', 'inbox.com',
  'fastmail.com', 'hey.com',
])

const FEATURES: { icon: IconName; text: string }[] = [
  { icon: 'check', text: 'Auto-resolves IT & HR tickets instantly' },
  { icon: 'lock', text: 'Full audit trail on every AI decision' },
  { icon: 'people', text: 'Multi-tenant with role-based access' },
]

const LABEL = 'mb-1.5 block text-xs font-semibold uppercase tracking-widest text-slate-500'
const INPUT = 'min-h-[44px] w-full rounded-xl border border-slate-300 bg-slate-50/50 px-3.5 py-2.5 text-sm text-slate-900 transition-shadow placeholder:text-slate-500 hover:border-slate-400 focus:border-transparent focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500 aria-[invalid=true]:border-red-500'
const SUBMIT = 'flex min-h-[46px] w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-indigo-600 to-indigo-700 py-3 text-sm font-semibold text-white shadow-sm transition-all hover:from-indigo-700 hover:to-violet-700 hover:shadow-md disabled:from-slate-200 disabled:to-slate-200 disabled:text-slate-600 disabled:shadow-none'
const LINK = 'rounded font-semibold text-indigo-600 transition-colors hover:text-indigo-800'
const QUIET = 'rounded font-medium text-slate-500 transition-colors hover:text-slate-800'

function Input({ label, hint, error, aside, id, type = 'text', mono, ...input }:
  InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: ReactNode; error?: string | null; aside?: ReactNode; mono?: boolean }) {
  const auto = useId()
  const [show, setShow] = useState(false)
  const fid = id ?? auto
  const secret = type === 'password'
  const note = error || hint
  return (
    <div>
      <label htmlFor={fid} className={LABEL}>{label}</label>
      <div className="relative">
        <input id={fid} type={secret && show ? 'text' : type} className={`${INPUT} ${secret ? 'pr-12' : ''} ${mono ? 'font-mono' : ''}`}
          aria-invalid={Boolean(error)} aria-describedby={note ? `${fid}-note` : undefined} {...input} />
        {secret && (
          <button type="button" onClick={() => setShow((v) => !v)} aria-label={`${show ? 'Hide' : 'Show'} ${label.toLowerCase()}`}
            className="absolute inset-y-0 right-0 flex w-11 items-center justify-center rounded-xl text-slate-500 hover:text-slate-800">
            <Icon name={show ? 'eyeOff' : 'eye'} className="h-[18px] w-[18px]" />
          </button>
        )}
      </div>
      {note && <p id={`${fid}-note`} className={`mt-1.5 text-xs ${error ? 'font-medium text-red-700' : 'text-slate-500'}`}>{note}</p>}
      {aside}
    </div>
  )
}

function Submit({ busy, busyLabel, disabled, children }: { busy: boolean; busyLabel: string; disabled?: boolean; children: ReactNode }) {
  return (
    <button type="submit" disabled={busy || disabled} aria-busy={busy || undefined} className={SUBMIT}>
      {busy ? <><Spinner />{busyLabel}</> : children}
    </button>
  )
}

function Mark({ className }: { className: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} fill="none" aria-hidden="true">
      <path d="M12 4.5v8M5.5 19.5l6.5-7 6.5 7" stroke="#fff" strokeOpacity=".75" strokeWidth="1.8" strokeLinecap="round" />
      <g fill="#fff"><circle cx="12" cy="4.5" r="2.25" /><circle cx="5.5" cy="19.5" r="2.25" /><circle cx="18.5" cy="19.5" r="2.25" /><circle cx="12" cy="12.5" r="3.25" /></g>
    </svg>
  )
}

const BRAND = 'relative overflow-hidden bg-gradient-to-br from-indigo-700 via-indigo-600 to-violet-700'

/** Beside the form on wide screens. */
function BrandPanel() {
  return (
    <div className={`${BRAND} flex w-full flex-col px-8 pb-8 pt-10`}>
      <div aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-hidden">
        <div className="absolute -right-20 -top-20 h-72 w-72 rounded-full bg-white/5" />
        <div className="absolute -right-12 top-1/3 h-40 w-40 rounded-full bg-violet-500/20" />
        <div className="absolute -bottom-20 -left-12 h-64 w-64 rounded-full bg-indigo-900/30" />
      </div>
      <div className="relative mb-10 flex items-center gap-3">
        <div className="flex h-11 w-11 flex-shrink-0 items-center justify-center rounded-2xl bg-white/15 shadow-inner"><Mark className="h-6 w-6" /></div>
        <div>
          <p className="text-xl font-bold leading-none tracking-tight text-white">NeuraDesk</p>
          <p className="mt-1.5 text-[11px] font-medium uppercase leading-none tracking-widest text-indigo-100">AI Service Desk</p>
        </div>
      </div>
      <div className="relative flex-1">
        <p className="mb-3 text-3xl font-bold leading-snug text-white">IT &amp; HR tickets,<br /><span className="text-indigo-200">resolved in seconds.</span></p>
        <p className="mb-8 max-w-[270px] text-sm leading-relaxed text-indigo-100">
          Four specialized AI agents work in concert to triage, retrieve, execute, and escalate — automatically.
        </p>
        <ul className="space-y-3">
          {FEATURES.map(({ icon, text }) => (
            <li key={text} className="flex items-center gap-3 text-sm text-indigo-100">
              <span className="flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-lg bg-white/10 text-white"><Icon name={icon} className="h-4 w-4" weight={2} /></span>
              {text}
            </li>
          ))}
        </ul>
      </div>
      <dl className="relative mt-8 grid grid-cols-3 gap-4 border-t border-white/15 pt-7 text-center">
        {[['4', 'AI Agents'], ['Secs', 'To resolve'], ['MIT', 'Open Source']].map(([value, label]) => (
          <div key={label} className="flex flex-col-reverse">
            <dt className="mt-1 text-[11px] font-medium text-indigo-100">{label}</dt>
            <dd className="text-lg font-bold leading-none text-white">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}

function Shell({ children }: { children: ReactNode }) {
  return (
    <main className="midnight flex min-h-dvh items-start justify-center px-4 py-5 sm:items-center sm:py-12">
      <div className="w-full max-w-lg overflow-hidden rounded-2xl bg-white shadow-2xl lg:flex lg:min-h-[560px] lg:max-w-4xl">
        <div className="hidden w-80 flex-shrink-0 lg:flex xl:w-96"><BrandPanel /></div>
        {/* On a phone the brand is one slim bar, so the form is on the first screen. */}
        <div className={`${BRAND} flex items-center gap-3 px-6 py-4 lg:hidden`}>
          <span className="flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-xl bg-white/15"><Mark className="h-5 w-5" /></span>
          <div className="min-w-0">
            <p className="text-base font-bold leading-tight text-white">NeuraDesk</p>
            <p className="text-[13px] leading-snug text-indigo-100">IT &amp; HR tickets, resolved in seconds.</p>
          </div>
        </div>
        <div className="flex min-w-0 flex-1 flex-col">{children}</div>
      </div>
    </main>
  )
}

/** Six boxes drawn over one real field, so pasting, autofill and screen readers all work. */
function CodeInput({ value, onChange, inputRef }: { value: string; onChange: (v: string) => void; inputRef: React.RefObject<HTMLInputElement> }) {
  const [focused, setFocused] = useState(false)
  const at = Math.min(value.length, 5)
  return (
    <div>
      <label htmlFor="code" className={`${LABEL} text-center`}>6-digit code</label>
      <div className="relative mx-auto max-w-[320px]">
        <input id="code" ref={inputRef} type="text" inputMode="numeric" autoComplete="one-time-code" value={value}
          onChange={(e) => onChange(e.target.value.replace(/\D/g, '').slice(0, 6))}
          onFocus={() => setFocused(true)} onBlur={() => setFocused(false)}
          onSelect={(e) => { const el = e.currentTarget; if (el.selectionStart !== value.length) el.setSelectionRange(value.length, value.length) }}
          className="absolute inset-0 z-10 h-full w-full cursor-text opacity-0" />
        <div aria-hidden="true" className="grid grid-cols-6 gap-2">
          {Array.from({ length: 6 }, (_, i) => (
            <span key={i} className={`flex h-12 items-center justify-center rounded-xl border-2 text-xl font-bold transition-colors ${
              value[i] ? 'border-indigo-500 bg-indigo-50 text-indigo-700' : focused && i === at ? 'border-indigo-500 bg-indigo-50/40' : 'border-slate-300 bg-white'}`}>
              {value[i] ?? ''}
            </span>
          ))}
        </div>
      </div>
    </div>
  )
}

export default function LoginForm({ onLogin, notice = null }: Props) {
  const [tab, setTab] = useState<Tab>('login')
  const [step, setStep] = useState<Step>('details')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [firstName, setFirstName] = useState('')
  const [lastName, setLastName] = useState('')
  const [orgMode, setOrgMode] = useState<OrgMode>('create')
  const [orgName, setOrgName] = useState('')
  const [inviteCode, setInviteCode] = useState('')
  const [orgToken, setOrgToken] = useState('')
  const [config, setConfig] = useState({ org_creation_restricted: false, work_email_required: false })
  const [code, setCode] = useState('')
  const [devCode, setDevCode] = useState<string | null>(null)
  const [newPassword, setNewPassword] = useState('')
  const [wait, setWait] = useState(0)
  const [error, setError] = useState<string | null>(notice)
  const [info, setInfo] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const codeRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (wait <= 0) return
    const id = setTimeout(() => setWait((w) => w - 1), 1000)
    return () => clearTimeout(id)
  }, [wait])

  useEffect(() => {
    api<typeof config>('/auth/config', null).then((r) => { if (r.ok) setConfig(r.data) })
  }, [])

  // The code field is the only thing to do on these steps.
  useEffect(() => { if (step === 'verify' || step === 'reset') codeRef.current?.focus() }, [step])

  const personalEmail = config.work_email_required && tab === 'register' && PERSONAL_DOMAINS.has(email.split('@').pop()?.toLowerCase() ?? '')

  function moveTo(next: Step) {
    setStep(next)
    setError(null)
    setInfo(null)
    setCode('')
  }

  function retryCode(message: string) {
    setError(message)
    setCode('')
    codeRef.current?.focus()
  }

  /** Email a code; true when it was accepted. Reset and sign-up codes have their own endpoints. */
  async function requestCode(kind: 'verify' | 'reset'): Promise<boolean> {
    const r = await api<{ dev_otp?: string }>(kind === 'reset' ? '/auth/forgot-password' : '/auth/resend-otp', null, {
      method: 'POST', json: { email }, fallback: 'The code could not be sent. Check the email address.',
    })
    if (!r.ok) { setError(r.error); return false }
    setDevCode(r.data?.dev_otp ?? null)
    setWait(RESEND_WAIT)
    return true
  }

  async function submitDetails(e: FormEvent) {
    e.preventDefault()
    setError(null)
    if (tab === 'register' && isPasswordTooLong(password)) { setError(PASSWORD_TOO_LONG); return }
    setBusy(true)
    if (tab === 'login') {
      const r = await api<{ access_token: string }>('/auth/login', null, { method: 'POST', json: { email, password }, fallback: 'That email and password don’t match.' })
      if (r.ok) { onLogin(r.data.access_token); return }
      if (r.code === 'EMAIL_NOT_VERIFIED') {
        // The code from sign-up has probably expired by now, so send a fresh one.
        moveTo('verify')
        await requestCode('verify')
      } else setError(r.error)
    } else {
      const org = orgMode === 'join' ? { invite_code: inviteCode.trim() } : { org_name: orgName, ...(orgToken ? { org_creation_token: orgToken } : {}) }
      const r = await api<{ dev_otp?: string }>('/auth/register', null, {
        method: 'POST', json: { email, password, first_name: firstName, last_name: lastName, ...org }, fallback: 'Your account could not be created.',
      })
      if (r.ok) { moveTo('verify'); setDevCode(r.data?.dev_otp ?? null); setWait(RESEND_WAIT) } else setError(r.error)
    }
    setBusy(false)
  }

  async function verify(value: string) {
    if (busy || value.length < 6) return
    setBusy(true)
    setError(null)
    const r = await api<{ access_token: string }>('/auth/verify-otp', null, { method: 'POST', json: { email, otp: value }, fallback: 'That code is not right.' })
    if (r.ok) { onLogin(r.data.access_token); return }
    setBusy(false)
    retryCode(r.error)
  }

  async function submitForgot(e: FormEvent) {
    e.preventDefault()
    setError(null)
    setBusy(true)
    if (await requestCode('reset')) { moveTo('reset'); setNewPassword('') }
    setBusy(false)
  }

  async function submitReset(e: FormEvent) {
    e.preventDefault()
    if (code.length < 6) { setError('Enter the 6-digit code from the email.'); codeRef.current?.focus(); return }
    if (isPasswordTooLong(newPassword)) { setError(PASSWORD_TOO_LONG); return }
    setBusy(true)
    setError(null)
    const r = await api<{ access_token: string }>('/auth/reset-password', null, {
      method: 'POST', json: { email, otp: code, new_password: newPassword }, fallback: 'The password could not be changed.',
    })
    if (r.ok) { onLogin(r.data.access_token); return }
    setBusy(false)
    retryCode(r.error)
  }

  async function resend() {
    setError(null)
    setInfo(null)
    if (await requestCode(step === 'reset' ? 'reset' : 'verify')) { setCode(''); setInfo('New code sent.'); codeRef.current?.focus() }
  }

  const messages = (
    <>
      {error && <Notice tone="error">{error}</Notice>}
      {info && !error && <Notice tone="done">{info}</Notice>}
    </>
  )

  const codeFooter = (back: Step) => (
    <>
      <div className="flex items-center justify-between text-sm">
        <button type="button" onClick={() => moveTo(back)} className={QUIET}>← Back</button>
        {wait > 0
          ? <span className="text-slate-500">Resend in {wait}s</span>
          : <button type="button" onClick={resend} className={LINK}>Resend code</button>}
      </div>
      {devCode && (
        <details className="rounded-xl border border-dashed border-amber-400 bg-amber-50 text-xs text-amber-900">
          <summary className="cursor-pointer px-3.5 py-3 font-semibold">Test server: show the code</summary>
          <p className="px-3.5 pb-3">Email isn’t set up here, so nothing was sent. Your code is <strong className="text-base tracking-widest">{devCode}</strong></p>
        </details>
      )}
    </>
  )

  const card = 'flex flex-1 flex-col justify-center gap-5 px-6 py-7 sm:px-8 sm:py-8'

  if (step === 'verify') return (
    <Shell>
      <form className={card} onSubmit={(e) => { e.preventDefault(); verify(code) }}>
        <div className="text-center">
          <span className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-indigo-50 text-indigo-600 ring-1 ring-indigo-100"><Icon name="mail" className="h-7 w-7" /></span>
          <h1 className="mt-4 text-xl font-bold text-slate-900">Check your email</h1>
          <p className="mt-1 text-sm text-slate-500">We sent a 6-digit code to<br /><strong className="break-all font-semibold text-slate-800">{email}</strong></p>
        </div>
        <CodeInput value={code} inputRef={codeRef} onChange={(v) => { setCode(v); if (v.length === 6) verify(v) }} />
        {messages}
        <Submit busy={busy} busyLabel="Verifying…" disabled={code.length < 6}>Verify email</Submit>
        {codeFooter('details')}
      </form>
    </Shell>
  )

  if (step === 'forgot') return (
    <Shell>
      <form className={card} onSubmit={submitForgot}>
        <div>
          <h1 className="text-xl font-bold text-slate-900">Reset password</h1>
          <p className="mt-1 text-sm text-slate-500">We’ll send a 6-digit code to your email.</p>
        </div>
        {/* eslint-disable-next-line jsx-a11y/no-autofocus */}
        <Input id="forgot-email" label="Work email" type="email" required autoFocus autoComplete="email" placeholder="you@company.com" value={email} onChange={(e) => setEmail(e.target.value)} />
        {messages}
        <Submit busy={busy} busyLabel="Sending…">Send reset code</Submit>
        <button type="button" onClick={() => moveTo('details')} className={`${QUIET} text-sm`}>← Back to sign in</button>
      </form>
    </Shell>
  )

  if (step === 'reset') return (
    <Shell>
      <form className={card} onSubmit={submitReset}>
        <div>
          <h1 className="text-xl font-bold text-slate-900">New password</h1>
          <p className="mt-1 text-sm text-slate-500">If <strong className="break-all font-semibold text-slate-800">{email}</strong> has an account, a code is on its way.</p>
        </div>
        <CodeInput value={code} inputRef={codeRef} onChange={setCode} />
        <Input id="new-pw" label="New password" type="password" required minLength={8} autoComplete="new-password" placeholder="Min 8 characters"
          value={newPassword} onChange={(e) => setNewPassword(e.target.value)} />
        {messages}
        <Submit busy={busy} busyLabel="Saving…">Reset password</Submit>
        {codeFooter('forgot')}
      </form>
    </Shell>
  )

  const registering = tab === 'register'
  function switchTab(next: Tab) {
    if (next === tab) return
    setTab(next)
    setPassword('')
    setError(null)
  }

  return (
    <Shell>
      <h1 className="sr-only">{registering ? 'Create your NeuraDesk account' : 'Sign in to NeuraDesk'}</h1>
      <div role="group" aria-label="Sign in or create an account" className="flex border-b border-slate-200 bg-slate-50">
        {(['login', 'register'] as const).map((t) => (
          <button key={t} type="button" aria-pressed={tab === t} onClick={() => switchTab(t)}
            className={`min-h-[50px] flex-1 border-b-2 text-sm font-semibold transition-colors focus-visible:outline-offset-[-4px] ${
              tab === t ? 'border-indigo-600 bg-white text-indigo-600' : 'border-transparent text-slate-500 hover:bg-white/60 hover:text-slate-800'}`}>
            {t === 'login' ? 'Sign in' : 'Create account'}
          </button>
        ))}
      </div>
      <form onSubmit={submitDetails} className="space-y-4 px-6 py-6 sm:px-8 sm:py-7">
        {registering && (
          <div className="grid grid-cols-2 gap-3">
            <Input id="first-name" label="First name" required maxLength={100} autoComplete="given-name" placeholder="Jane" value={firstName} onChange={(e) => setFirstName(e.target.value)} />
            <Input id="last-name" label="Last name" required maxLength={100} autoComplete="family-name" placeholder="Smith" value={lastName} onChange={(e) => setLastName(e.target.value)} />
          </div>
        )}
        <Input id="email" label="Work email" type="email" required autoComplete="email" placeholder="you@company.com" value={email} onChange={(e) => setEmail(e.target.value)}
          error={personalEmail ? 'Use your work email, not a personal one.' : null} />
        <Input key={tab} id="password" label="Password" type="password" required minLength={registering ? 8 : 1} autoComplete={registering ? 'new-password' : 'current-password'}
          placeholder={registering ? 'Min 8 characters' : '••••••••'} value={password} onChange={(e) => setPassword(e.target.value)}
          aside={!registering && <div className="mt-2 text-right"><button type="button" onClick={() => moveTo('forgot')} className={`${LINK} text-xs`}>Forgot password?</button></div>} />

        {registering && (
          <div>
            <p className={LABEL} aria-hidden="true">Organisation</p>
            <div role="group" aria-label="Organisation" className="mb-3 flex overflow-hidden rounded-xl border border-slate-300">
              {(['create', 'join'] as const).map((m) => (
                <button key={m} type="button" aria-pressed={orgMode === m} onClick={() => { setOrgMode(m); setError(null) }}
                  className={`min-h-[42px] flex-1 text-xs font-semibold transition-colors focus-visible:outline-offset-[-4px] ${
                    orgMode === m ? 'bg-indigo-600 text-white focus-visible:outline-white' : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900'}`}>
                  {m === 'create' ? 'Create new' : 'Join with code'}
                </button>
              ))}
            </div>
            {orgMode === 'create' ? (
              <div className="space-y-4">
                <Input id="org-name" label="Organisation name" required minLength={2} maxLength={100} autoComplete="organization" placeholder="Acme Corp, DevOps Team…" value={orgName} onChange={(e) => setOrgName(e.target.value)}
                  hint="You become the admin, and can invite your team." />
                {config.org_creation_restricted && (
                  <Input id="org-token" label="Set-up token" type="password" required autoComplete="off" placeholder="From whoever runs this server" value={orgToken} onChange={(e) => setOrgToken(e.target.value)}
                    hint="New organisations need a token on this server." />
                )}
              </div>
            ) : (
              <Input id="invite-code" label="Invite code" required mono autoComplete="off" spellCheck={false} placeholder="Paste your invite code" value={inviteCode} onChange={(e) => setInviteCode(e.target.value)}
                hint="Ask your admin for one. They create it on the People page." />
            )}
          </div>
        )}

        {messages}
        <Submit busy={busy} busyLabel={registering ? 'Creating account…' : 'Signing in…'} disabled={personalEmail}>{registering ? 'Continue' : 'Sign in'}</Submit>
      </form>
    </Shell>
  )
}
