import { useId, useState, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode } from 'react'
import { statusMeta, type Tone } from '../lib/tickets'

// The shared pieces every page is built from, so they look and behave the same.

// ── Icons (Heroicons, MIT) ───────────────────────────────────────────────────

const PATHS = {
  plus: 'M12 4.5v15m7.5-7.5h-15',
  check: 'M4.5 12.75l6 6 9-13.5',
  close: 'M6 18L18 6M6 6l12 12',
  chevron: 'M19.5 8.25l-7.5 7.5-7.5-7.5',
  search: 'M21 21l-5.197-5.197m0 0A7.5 7.5 0 105.196 5.196a7.5 7.5 0 0010.607 10.607z',
  refresh: 'M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0l3.181 3.183a8.25 8.25 0 0013.803-3.7M4.031 9.865a8.25 8.25 0 0113.803-3.7l3.181 3.182m0-4.991v4.99',
  pencil: 'M16.862 4.487l1.687-1.688a1.875 1.875 0 112.652 2.652L6.832 19.82a4.5 4.5 0 01-1.897 1.13l-2.685.8.8-2.685a4.5 4.5 0 011.13-1.897L16.863 4.487z',
  ticket: 'M16.5 6v.75m0 3v.75m0 3v.75m0 3V18m-9-5.25h5.25M7.5 15h3M3.375 5.25c-.621 0-1.125.504-1.125 1.125v3.026a2.999 2.999 0 010 5.198v3.026c0 .621.504 1.125 1.125 1.125h17.25c.621 0 1.125-.504 1.125-1.125v-3.026a2.999 2.999 0 010-5.198V6.375c0-.621-.504-1.125-1.125-1.125H3.375z',
  shield: 'M9 12.75L11.25 15 15 9.75m-3-7.036A11.959 11.959 0 013.598 6 11.99 11.99 0 003 9.749c0 5.592 3.824 10.29 9 11.623 5.176-1.332 9-6.03 9-11.622 0-1.31-.21-2.571-.598-3.751h-.152c-3.196 0-6.1-1.248-8.25-3.285z',
  person: 'M15.75 6a3.75 3.75 0 11-7.5 0 3.75 3.75 0 017.5 0zM4.501 20.118a7.5 7.5 0 0114.998 0A17.933 17.933 0 0112 21.75c-2.676 0-5.216-.584-7.499-1.632z',
  people: 'M15 19.128a9.38 9.38 0 002.625.372 9.337 9.337 0 004.121-.952 4.125 4.125 0 00-7.533-2.493M15 19.128v-.003c0-1.113-.285-2.16-.786-3.07M15 19.128v.106A12.318 12.318 0 018.624 21c-2.331 0-4.512-.645-6.374-1.766l-.001-.109a6.375 6.375 0 0111.964-3.07M12 6.375a3.375 3.375 0 11-6.75 0 3.375 3.375 0 016.75 0zm8.25 2.25a2.625 2.625 0 11-5.25 0 2.625 2.625 0 015.25 0z',
  book: 'M12 6.042A8.967 8.967 0 006 3.75c-1.052 0-2.062.18-3 .512v14.25A8.987 8.987 0 016 18c2.305 0 4.408.867 6 2.292m0-14.25a8.966 8.966 0 016-2.292c1.052 0 2.062.18 3 .512v14.25A8.987 8.987 0 0018 18a8.967 8.967 0 00-6 2.292m0-14.25v14.25',
  inbox: 'M2.25 13.5h3.86a2.25 2.25 0 012.012 1.244l.256.512a2.25 2.25 0 002.013 1.244h3.218a2.25 2.25 0 002.013-1.244l.256-.512a2.25 2.25 0 012.013-1.244h3.859m-19.5.338V18a2.25 2.25 0 002.25 2.25h15A2.25 2.25 0 0021.75 18v-4.162c0-.224-.034-.447-.1-.661L19.24 5.338a2.25 2.25 0 00-2.15-1.588H6.911a2.25 2.25 0 00-2.15 1.588L2.35 13.177a2.25 2.25 0 00-.1.661z',
  clock: 'M12 6v6h4.5m4.5 0a9 9 0 11-18 0 9 9 0 0118 0z',
  settings: 'M10.5 6h9.75M10.5 6a1.5 1.5 0 11-3 0m3 0a1.5 1.5 0 10-3 0M3.75 6H7.5m3 12h9.75m-9.75 0a1.5 1.5 0 01-3 0m3 0a1.5 1.5 0 00-3 0m-3.75 0H7.5m9-6h3.75m-3.75 0a1.5 1.5 0 01-3 0m3 0a1.5 1.5 0 00-3 0m-9.75 0h9.75',
  signOut: 'M15.75 9V5.25A2.25 2.25 0 0013.5 3h-6a2.25 2.25 0 00-2.25 2.25v13.5A2.25 2.25 0 007.5 21h6a2.25 2.25 0 002.25-2.25V15m3 0l3-3m0 0l-3-3m3 3H9',
  upload: 'M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5m-13.5-9L12 3m0 0l4.5 4.5M12 3v13.5',
  download: 'M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5M16.5 12L12 16.5m0 0L7.5 12m4.5 4.5V3',
  copy: 'M15.75 17.25v3.375c0 .621-.504 1.125-1.125 1.125h-9.75a1.125 1.125 0 01-1.125-1.125V7.875c0-.621.504-1.125 1.125-1.125H6.75a9.06 9.06 0 011.5.124m7.5 10.376h3.375c.621 0 1.125-.504 1.125-1.125V11.25c0-4.46-3.243-8.161-7.5-8.876a9.06 9.06 0 00-1.5-.124H9.375c-.621 0-1.125.504-1.125 1.125v3.5m7.5 10.375H9.375a1.125 1.125 0 01-1.125-1.125v-9.25m12 6.625v-1.875a3.375 3.375 0 00-3.375-3.375h-1.5a1.125 1.125 0 01-1.125-1.125v-1.5a3.375 3.375 0 00-3.375-3.375H9.75',
  image: 'M2.25 15.75l5.159-5.159a2.25 2.25 0 013.182 0l5.159 5.159m-1.5-1.5l1.409-1.409a2.25 2.25 0 013.182 0l2.909 2.909m-18 3.75h16.5a1.5 1.5 0 001.5-1.5V6a1.5 1.5 0 00-1.5-1.5H3.75A1.5 1.5 0 002.25 6v12a1.5 1.5 0 001.5 1.5zm10.5-11.25h.008v.008h-.008V8.25zm.375 0a.375.375 0 11-.75 0 .375.375 0 01.75 0z',
  warning: 'M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z',
  info: 'M11.25 11.25l.041-.02a.75.75 0 011.063.852l-.708 2.836a.75.75 0 001.063.853l.041-.021M21 12a9 9 0 11-18 0 9 9 0 0118 0zm-9-3.75h.008v.008H12V8.25z',
  mail: 'M21.75 6.75v10.5a2.25 2.25 0 01-2.25 2.25h-15a2.25 2.25 0 01-2.25-2.25V6.75m19.5 0A2.25 2.25 0 0019.5 4.5h-15a2.25 2.25 0 00-2.25 2.25m19.5 0v.243a2.25 2.25 0 01-1.07 1.916l-7.5 4.615a2.25 2.25 0 01-2.36 0L3.32 8.91a2.25 2.25 0 01-1.07-1.916V6.75',
  lock: 'M16.5 10.5V6.75a4.5 4.5 0 10-9 0v3.75m-.75 11.25h10.5a2.25 2.25 0 002.25-2.25v-6.75a2.25 2.25 0 00-2.25-2.25H6.75a2.25 2.25 0 00-2.25 2.25v6.75a2.25 2.25 0 002.25 2.25z',
  key: 'M15.75 5.25a3 3 0 013 3m3 0a6 6 0 01-7.029 5.912c-.563-.097-1.159.026-1.563.43L10.5 17.25H8.25v2.25H6v2.25H2.25v-2.818c0-.597.237-1.17.659-1.591l6.499-6.499c.404-.404.527-1 .43-1.563A6 6 0 1121.75 8.25z',
  wifi: 'M8.288 15.038a5.25 5.25 0 017.424 0M5.106 11.856c3.807-3.808 9.98-3.808 13.788 0M1.924 8.674c5.565-5.565 14.587-5.565 20.152 0M12.53 18.22l-.53.53-.53-.53a.75.75 0 011.06 0z',
  calendar: 'M6.75 3v2.25M17.25 3v2.25M3 18.75V7.5a2.25 2.25 0 012.25-2.25h13.5A2.25 2.25 0 0121 7.5v11.25m-18 0A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75m-18 0v-7.5A2.25 2.25 0 015.25 9h13.5A2.25 2.25 0 0121 11.25v7.5',
  eye: 'M2.036 12.322a1.012 1.012 0 010-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178z M15 12a3 3 0 11-6 0 3 3 0 016 0z',
  eyeOff: 'M3.98 8.223A10.477 10.477 0 001.934 12C3.226 16.338 7.244 19.5 12 19.5c.993 0 1.953-.138 2.863-.395M6.228 6.228A10.45 10.45 0 0112 4.5c4.756 0 8.773 3.162 10.065 7.498a10.523 10.523 0 01-4.293 5.774M6.228 6.228L3 3m3.228 3.228l3.65 3.65m7.894 7.894L21 21m-3.228-3.228l-3.65-3.65m0 0a3 3 0 10-4.243-4.243m4.242 4.242L9.88 9.88',
  desktop: 'M9 17.25v1.007a3 3 0 01-.879 2.122L7.5 21h9l-.621-.621A3 3 0 0115 18.257V17.25m6-12V15a2.25 2.25 0 01-2.25 2.25H5.25A2.25 2.25 0 013 15V5.25m18 0A2.25 2.25 0 0018.75 3H5.25A2.25 2.25 0 003 5.25m18 0H3',
  phone: 'M10.5 1.5H8.25A2.25 2.25 0 006 3.75v16.5a2.25 2.25 0 002.25 2.25h7.5A2.25 2.25 0 0018 20.25V3.75a2.25 2.25 0 00-2.25-2.25H13.5m-3 0V3h3V1.5m-3 0h3m-3 18.75h3',
  bolt: 'M3.75 13.5l10.5-11.25L12 10.5h8.25L9.75 21.75 12 13.5H3.75z',
  external: 'M13.5 6H5.25A2.25 2.25 0 003 8.25v10.5A2.25 2.25 0 005.25 21h10.5A2.25 2.25 0 0018 18.75V10.5m-10.5 6L21 3m0 0h-5.25M21 3v5.25',
} as const

export type IconName = keyof typeof PATHS

export function Icon({ name, className = 'h-5 w-5', weight = 1.6 }: { name: IconName; className?: string; weight?: number }) {
  return (
    <svg className={`flex-shrink-0 ${className}`} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={weight} aria-hidden="true">
      <path strokeLinecap="round" strokeLinejoin="round" d={PATHS[name]} />
    </svg>
  )
}

export function Spinner({ className = 'h-4 w-4' }: { className?: string }) {
  return (
    <svg className={`flex-shrink-0 animate-spin ${className}`} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" />
      <path d="M12 2a10 10 0 0110 10" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  )
}

/** The NeuraDesk mark (the same drawing as the favicon). */
export function Logo({ className = 'h-9 w-9' }: { className?: string }) {
  return (
    <svg className={`flex-shrink-0 ${className}`} viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="8" fill="#4F46E5" />
      <path d="M16 7v9M7 25l9-9 9 9" stroke="#fff" strokeOpacity=".75" strokeWidth="2" strokeLinecap="round" fill="none" />
      <g fill="#fff"><circle cx="16" cy="7" r="2.75" /><circle cx="7" cy="25" r="2.75" /><circle cx="25" cy="25" r="2.75" /><circle cx="16" cy="16" r="4" /></g>
    </svg>
  )
}

// ── Buttons ──────────────────────────────────────────────────────────────────

type Variant = 'primary' | 'secondary' | 'danger' | 'dangerQuiet' | 'quiet'

const VARIANT: Record<Variant, string> = {
  primary: 'bg-gradient-to-r from-brand-600 to-brand-700 text-white shadow-sm shadow-brand-600/25 hover:from-brand-700 hover:to-brand-800 active:from-brand-800 disabled:from-mist-deep disabled:to-mist-deep disabled:text-ink-mute disabled:shadow-none',
  secondary: 'border border-line-strong bg-white text-ink hover:border-ink-mute hover:bg-mist disabled:opacity-50',
  danger: 'bg-danger-600 text-white hover:bg-danger-700 disabled:opacity-50',
  dangerQuiet: 'border border-line-strong bg-white text-danger-700 hover:border-danger-600 hover:bg-danger-50 disabled:opacity-50',
  quiet: 'text-ink-soft hover:bg-mist-deep hover:text-ink disabled:opacity-50',
}

export function buttonClass(variant: Variant = 'primary', small = false): string {
  return `inline-flex items-center justify-center gap-2 rounded-xl font-semibold transition active:translate-y-px motion-reduce:active:translate-y-0 ${
    small ? 'min-h-[44px] px-3.5 sm:min-h-[36px] sm:px-3 py-1.5 text-sm' : 'min-h-[44px] px-5 py-2.5 text-[15px]'} ${VARIANT[variant]}`
}

export function Button({ variant = 'primary', small, busy, icon, className = '', children, disabled, type = 'button', ...rest }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; small?: boolean; busy?: boolean; icon?: IconName }) {
  return (
    <button type={type} disabled={disabled || busy} aria-busy={busy || undefined} className={`${buttonClass(variant, small)} ${className}`} {...rest}>
      {busy ? <Spinner /> : icon && <Icon name={icon} className="h-4 w-4" weight={2} />}
      {children}
    </button>
  )
}

/** A button that asks once more, in place, before doing something that can't be undone. */
export function ConfirmButton({ label, question, confirmLabel, busy, onConfirm, ariaLabel }: {
  label: string; question: string; confirmLabel: string; busy?: boolean; onConfirm: () => void; ariaLabel?: string
}) {
  const [asking, setAsking] = useState(false)
  if (!asking) return <Button variant="dangerQuiet" small onClick={() => setAsking(true)} aria-label={ariaLabel}>{label}</Button>
  return (
    <span className="reveal flex flex-wrap items-center gap-2" role="group" aria-label={question}
      onKeyDown={(e) => { if (e.key === 'Escape') setAsking(false) }}>
      <span className="text-sm font-medium text-ink">{question}</span>
      {/* eslint-disable-next-line jsx-a11y/no-autofocus */}
      <Button variant="quiet" small autoFocus disabled={busy} onClick={() => setAsking(false)}>Cancel</Button>
      <Button variant="danger" small busy={busy} onClick={onConfirm}>{confirmLabel}</Button>
    </span>
  )
}

/** Copy text; works without the clipboard API too (plain http on a local network). */
async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    const el = document.createElement('textarea')
    el.value = text
    el.style.position = 'fixed'
    el.style.opacity = '0'
    document.body.appendChild(el)
    el.select()
    const ok = document.execCommand('copy')
    el.remove()
    return ok
  }
}

export function CopyButton({ text, label = 'Copy' }: { text: string; label?: string }) {
  const [state, setState] = useState<'idle' | 'done' | 'failed'>('idle')
  return (
    <Button variant="secondary" small icon={state === 'done' ? 'check' : 'copy'}
      onClick={async () => { setState(await copyText(text) ? 'done' : 'failed'); setTimeout(() => setState('idle'), 2000) }}>
      <span aria-live="polite">{state === 'done' ? 'Copied' : state === 'failed' ? 'Select and copy it' : label}</span>
    </Button>
  )
}

// ── Fields ───────────────────────────────────────────────────────────────────

export function Field({ label, hint, error, className = '', id, ...input }:
  InputHTMLAttributes<HTMLInputElement> & { label: ReactNode; hint?: ReactNode; error?: string | null }) {
  const auto = useId()
  const fid = id ?? auto
  const note = error || hint
  return (
    <div className={className}>
      <label htmlFor={fid} className="mb-1.5 block text-sm font-semibold text-ink">{label}</label>
      <input id={fid} className="field" aria-invalid={Boolean(error)} aria-describedby={note ? `${fid}-note` : undefined} {...input} />
      {note && <p id={`${fid}-note`} className={`mt-1.5 text-sm ${error ? 'font-medium text-danger-700' : 'text-ink-mute'}`}>{note}</p>}
    </div>
  )
}

export function PasswordField({ id, label, hint, aside, ...input }:
  InputHTMLAttributes<HTMLInputElement> & { id: string; label: string; hint?: string; aside?: ReactNode }) {
  const [show, setShow] = useState(false)
  return (
    <div>
      <div className="mb-1.5 flex items-baseline justify-between gap-3">
        <label htmlFor={id} className="text-sm font-semibold text-ink">{label}</label>
        {aside}
      </div>
      <div className="relative">
        <input id={id} type={show ? 'text' : 'password'} className="field pr-12" aria-describedby={hint ? `${id}-note` : undefined} {...input} />
        <button type="button" onClick={() => setShow((v) => !v)} aria-label={`${show ? 'Hide' : 'Show'} ${label.toLowerCase()}`}
          className="absolute inset-y-0 right-0 flex w-11 items-center justify-center rounded-lg text-ink-mute hover:text-ink">
          <Icon name={show ? 'eyeOff' : 'eye'} />
        </button>
      </div>
      {hint && <p id={`${id}-note`} className="mt-1.5 text-sm text-ink-mute">{hint}</p>}
    </div>
  )
}

export function SearchBox({ label, value, onChange, placeholder }: { label: string; value: string; onChange: (v: string) => void; placeholder: string }) {
  return (
    <label className="relative block min-w-0 flex-1">
      <span className="sr-only">{label}</span>
      <Icon name="search" className="pointer-events-none absolute left-3.5 top-1/2 h-[18px] w-[18px] -translate-y-1/2 text-ink-mute" />
      <input type="search" value={value} maxLength={200} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} className="field pl-11" />
    </label>
  )
}

/** Two or more choices where one is always on. */
export function Choice<T extends string>({ label, options, value, onChange }: {
  label: string; options: { value: T; label: string }[]; value: T; onChange: (v: T) => void
}) {
  return (
    <div role="group" aria-label={label} className="flex rounded-lg bg-mist-deep p-1">
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={value === o.value} onClick={() => onChange(o.value)}
          className={`min-h-[44px] flex-1 sm:min-h-[36px] whitespace-nowrap rounded-md px-3.5 text-sm font-semibold transition-colors ${
            value === o.value ? 'bg-white text-ink shadow-sm' : 'text-ink-soft hover:text-ink'}`}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

export interface FilterOption { key: string; label: string; count?: number; urgent?: boolean }

/** One row of filters with counts; scrolls sideways on a phone. */
export function Filters({ label, options, value, onChange }: { label: string; options: FilterOption[]; value: string; onChange: (key: string) => void }) {
  return (
    <div role="group" aria-label={label} className="scroll-x -mx-1 flex gap-1 px-1 py-1">
      {options.map((o) => {
        const on = o.key === value
        return (
          <button key={o.key} type="button" aria-pressed={on} onClick={() => onChange(o.key)}
            className={`inline-flex min-h-[44px] sm:min-h-[36px] items-center gap-2 whitespace-nowrap rounded-lg px-3 text-sm font-semibold transition-colors ${
              on ? 'bg-brand-900 text-white' : 'text-ink-soft hover:bg-mist-deep hover:text-ink'}`}>
            {o.label}
            {o.count !== undefined && <Count n={o.count} urgent={o.urgent && o.count > 0} onDark={on} />}
          </button>
        )
      })}
    </div>
  )
}

/** A number next to a label. Brass when it counts things waiting for this person. */
export function Count({ n, urgent, onDark }: { n: number; urgent?: boolean; onDark?: boolean }) {
  return (
    <span className={`min-w-[20px] rounded-md px-1.5 text-center text-xs font-bold leading-5 ${
      urgent ? 'bg-brass-400 text-ink' : onDark ? 'bg-white/15 text-white' : 'bg-mist-deep text-ink-soft'}`}>{n}</span>
  )
}

// ── Status ───────────────────────────────────────────────────────────────────

const TONE_TEXT: Record<Tone, string> = {
  working: 'text-brand-700', you: 'text-brass-700', done: 'text-done-700', person: 'text-person-700', failed: 'text-danger-700', closed: 'text-ink-mute',
}
const TONE_ICON: Record<Tone, IconName> = {
  working: 'clock', you: 'shield', done: 'check', person: 'person', failed: 'warning', closed: 'close',
}

/** A ticket's status as icon and words: never colour alone. */
export function Status({ status, label }: { status: string; label?: string }) {
  const { tone, label: own } = statusMeta(status)
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap text-sm font-semibold ${TONE_TEXT[tone]}`}>
      {tone === 'working' ? <Spinner className="h-3.5 w-3.5" /> : <Icon name={TONE_ICON[tone]} className="h-4 w-4" weight={2} />}
      {label ?? own}
    </span>
  )
}

// ── Page furniture ───────────────────────────────────────────────────────────

export function PageHeader({ title, children, actions }: { title: ReactNode; children?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="mb-7 flex flex-wrap items-end justify-between gap-x-6 gap-y-4">
      <div className="min-w-0">
        <h1 className="display text-[28px] sm:text-[34px]">{title}</h1>
        {children && <p className="mt-2 max-w-[60ch] text-ink-soft">{children}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </header>
  )
}

/** A settings block: what it is on the left, the controls on the right. */
export function Section({ title, description, children }: { title: string; description: ReactNode; children: ReactNode }) {
  return (
    <section className="grid gap-4 border-t border-line py-8 first-of-type:border-t-0 first-of-type:pt-0 md:grid-cols-[230px_minmax(0,1fr)] md:gap-10">
      <div>
        <h2 className="heading text-[17px]">{title}</h2>
        <div className="mt-1 text-sm text-ink-mute">{description}</div>
      </div>
      <div className="min-w-0">{children}</div>
    </section>
  )
}

const NOTICE = {
  error: ['border-danger-200 bg-danger-50 text-danger-700', 'warning'],
  you: ['border-brass-200 bg-brass-50 text-brass-700', 'warning'],
  info: ['border-person-200 bg-person-50 text-person-700', 'info'],
  done: ['border-done-200 bg-done-50 text-done-700', 'check'],
} as const

export function Notice({ tone, children, action }: { tone: keyof typeof NOTICE; children: ReactNode; action?: ReactNode }) {
  const [cls, icon] = NOTICE[tone]
  return (
    <div role={tone === 'error' ? 'alert' : 'status'} className={`flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border px-4 py-3 text-sm font-medium ${cls}`}>
      <Icon name={icon} />
      <div className="min-w-0 flex-1 basis-48">{children}</div>
      {action}
    </div>
  )
}

/** An empty page is an invitation: say what goes here and how to start. */
export function Empty({ icon, title, children, action }: { icon: IconName; title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="panel px-6 py-14 text-center">
      <Icon name={icon} className="mx-auto h-9 w-9 text-brand-600" weight={1.3} />
      <p className="heading mt-4 text-lg">{title}</p>
      {children && <div className="mx-auto mt-1.5 max-w-[46ch] text-ink-mute">{children}</div>}
      {action && <div className="mt-6 flex flex-wrap justify-center gap-2">{action}</div>}
    </div>
  )
}

/** Grey rows in the shape of the list that is loading. */
export function Loading({ rows = 4 }: { rows?: number }) {
  return (
    <div className="panel divide-y divide-line" role="status" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="animate-pulse space-y-2.5 px-5 py-5">
          <div className="h-3.5 rounded bg-mist-deep" style={{ width: `${62 - i * 9}%` }} />
          <div className="h-3 w-1/4 rounded bg-mist" />
        </div>
      ))}
    </div>
  )
}

export function Pager({ offset, limit, total, onChange, newer = 'Previous', older = 'Next' }: {
  offset: number; limit: number; total: number; onChange: (offset: number) => void; newer?: string; older?: string
}) {
  if (total <= limit) return null
  return (
    <nav aria-label="Pages" className="mt-5 flex items-center justify-between gap-3">
      <span className="text-sm text-ink-mute">{offset + 1} to {Math.min(offset + limit, total)} of {total}</span>
      <span className="flex gap-2">
        <Button variant="secondary" small disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>{newer}</Button>
        <Button variant="secondary" small disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>{older}</Button>
      </span>
    </nav>
  )
}

export function Avatar({ first, last, email, className = 'h-10 w-10 text-sm', muted }: { first?: string; last?: string; email: string; className?: string; muted?: boolean }) {
  const initials = `${(first || email || '?')[0]}${last?.[0] ?? ''}`.toUpperCase()
  return (
    <span aria-hidden="true" className={`flex flex-shrink-0 items-center justify-center rounded-full font-bold ${muted ? 'bg-mist-deep text-ink-mute' : 'bg-brand-100 text-brand-800'} ${className}`}>{initials}</span>
  )
}

// ── The journey ──────────────────────────────────────────────────────────────

export interface Stop {
  key: string
  title: string
  note?: ReactNode
  state: 'done' | 'active' | 'you' | 'person' | 'failed' | 'todo'
}

const STOP_STATE: Record<Stop['state'], string> = {
  done: 'Done', active: 'Happening now', you: 'Waiting for you', person: 'With a person', failed: 'Stopped here', todo: 'Not yet',
}

/** The line a request travels along, one stop after another. */
export function Journey({ stops }: { stops: Stop[] }) {
  const marker: Record<Stop['state'], string> = {
    done: 'bg-brand-600 text-white',
    active: 'ping-soft border-2 border-brand-600 bg-white text-brand-600',
    you: 'bg-brass-400 text-ink',
    person: 'bg-person-500 text-white',
    failed: 'bg-danger-600 text-white',
    todo: 'border-2 border-line bg-white',
  }
  const icon: Partial<Record<Stop['state'], IconName>> = { done: 'check', you: 'shield', person: 'person', failed: 'close' }
  return (
    <ol>
      {stops.map((s, i) => {
        return (
          <li key={s.key} className="relative flex gap-4 pb-7 last:pb-0">
            {i < stops.length - 1 && (
              <span aria-hidden="true" className="absolute bottom-0 left-[13px] top-7 w-0.5 bg-line">
                <span className={`block h-full w-full origin-top bg-brand-600 transition-transform duration-500 ${s.state === 'done' ? 'scale-y-100' : 'scale-y-0'}`} />
              </span>
            )}
            <span aria-hidden="true" className={`relative flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-full transition-colors duration-300 ${marker[s.state]}`}>
              {icon[s.state] ? <Icon name={icon[s.state]!} className="h-4 w-4" weight={2.4} /> : s.state === 'active' && <span className="h-2 w-2 rounded-full bg-brand-600" />}
            </span>
            <div className="min-w-0 flex-1 pt-0.5">
              <p className={`font-semibold ${s.state === 'todo' ? 'text-ink-mute' : ''}`}>
                {s.title}<span className="sr-only">. {STOP_STATE[s.state]}</span>
              </p>
              {s.note && <div className="text-sm text-ink-mute">{s.note}</div>}
            </div>
          </li>
        )
      })}
    </ol>
  )
}
