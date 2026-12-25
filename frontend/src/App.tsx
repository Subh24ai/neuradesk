import { useCallback, useEffect, useRef, useState } from 'react'
import Profile from './components/Profile'
import AdminDashboard, { sectionsFor, type AdminSection } from './components/AdminDashboard'
import AgentTimeline from './components/AgentTimeline'
import Approvals, { type ApprovalList } from './components/Approvals'
import { NeedsActionBanner, RecentTickets, WhatHappens } from './components/HomePanels'
import LoginForm from './components/LoginForm'
import TicketForm, { clearDraft } from './components/TicketForm'
import TicketHistory from './components/TicketHistory'
import { Avatar, Count, Icon, Logo, type IconName } from './components/ui'
import { api } from './lib/api'
import { isStaff, type Actions } from './lib/tickets'
import { authFromToken, clearAuth, loadAuth, minutesLeft, saveAuth, type Auth } from './lib/auth'
import { go, useRoute } from './lib/route'
import { SESSION_ENDED_EVENT, type SessionEndReason } from './lib/session'

// ── Messages at the edge of the screen ───────────────────────────────────────

export type ToastVariant = 'success' | 'error' | 'info'
export type Notify = (message: string, variant?: ToastVariant) => void

interface Toast { id: number; message: string; variant: ToastVariant; leaving?: boolean }

const TOAST_ICON: Record<ToastVariant, IconName> = { success: 'check', error: 'warning', info: 'info' }

let lastToast = 0

function Toasts({ toasts, onDismiss }: { toasts: Toast[]; onDismiss: (id: number) => void }) {
  return (
    <div aria-live="polite" className="pointer-events-none fixed inset-x-4 bottom-24 z-50 flex flex-col items-center gap-2 sm:items-end lg:bottom-6 lg:right-6">
      {toasts.map((t) => (
        <div key={t.id} className={`on-dark pointer-events-auto flex max-w-sm items-start gap-3 rounded-xl px-4 py-3 text-sm font-medium text-white shadow-lift ${
          t.variant === 'error' ? 'bg-danger-700' : 'bg-ink'} ${t.leaving ? 'toast-out' : 'toast-in'}`}>
          <Icon name={TOAST_ICON[t.variant]} />
          <span className="min-w-0 flex-1 break-words">{t.message}</span>
          <button type="button" onClick={() => onDismiss(t.id)} aria-label="Dismiss" className="-m-1 rounded p-1 text-white/70 hover:text-white">
            <Icon name="close" className="h-4 w-4" weight={2} />
          </button>
        </div>
      ))}
    </div>
  )
}

// ── Navigation ───────────────────────────────────────────────────────────────

type View = 'new' | 'request' | 'tickets' | 'approvals' | 'admin' | 'profile'

const isView = (v: string): v is View => ['request', 'tickets', 'approvals', 'admin', 'profile'].includes(v)

function NavLink({ href, icon, label, active, count }: { href: string; icon: IconName; label: string; active: boolean; count?: number }) {
  return (
    <a href={href} aria-current={active ? 'page' : undefined}
      className={`flex min-h-[42px] items-center gap-3 rounded-lg px-3 text-[15px] font-medium transition-colors ${
        active ? 'bg-white text-brand-900' : 'text-white/80 hover:bg-white/10 hover:text-white'}`}>
      <Icon name={icon} />
      <span className="flex-1">{label}</span>
      {count ? <Count n={count} urgent /> : null}
    </a>
  )
}

// ── App ──────────────────────────────────────────────────────────────────────

interface Me { first_name: string; last_name: string; role: string; org_name: string; actions: Actions }

export default function App() {
  const route = useRoute()
  const [auth, setAuth] = useState<Auth | null>(loadAuth)
  const [notice, setNotice] = useState<string | null>(null)
  const [toasts, setToasts] = useState<Toast[]>([])
  const [online, setOnline] = useState(true)
  const [toReview, setToReview] = useState(0)
  const [toApprove, setToApprove] = useState<number | null>(null) // null: this person approves nothing
  const [actions, setActions] = useState<Actions | null>(null)
  const [prefill, setPrefill] = useState({ text: '', n: 0 })
  const [sent, setSent] = useState<{ id: string; text: string } | null>(null)
  const [sending, setSending] = useState(false)
  const [sendError, setSendError] = useState<string | null>(null)
  const mainRef = useRef<HTMLElement>(null)
  const token = auth?.token ?? null

  const signedOut = useCallback((why: string | null) => {
    clearAuth()
    clearDraft()
    setAuth(null)
    setNotice(why)
    setToReview(0)
    setToApprove(null)
    setActions(null)
    setSent(null)
    setSendError(null)
    setPrefill({ text: '', n: 0 })
  }, [])

  // The server decides role and name; the token only holds what was true at sign-in.
  // Checked on load, when the tab is opened again and every 2 minutes, so a change by
  // an admin shows without signing in again.
  useEffect(() => {
    if (!token) return
    let stopped = false
    async function sync() {
      const me = await api<Me>('/auth/me', token)
      if (stopped || !me.ok) return
      setActions(me.data.actions)
      setAuth((prev) => {
        if (!prev || prev.token !== token) return prev
        const next = { ...prev, role: me.data.role, firstName: me.data.first_name, lastName: me.data.last_name, orgName: me.data.org_name }
        if ((Object.keys(next) as (keyof Auth)[]).every((k) => next[k] === prev[k])) return prev
        saveAuth(next)
        return next
      })
      const mine = await api<ApprovalList>('/approvals', token)
      if (stopped) return
      if (mine.ok) setToApprove(mine.data.is_approver ? mine.data.waiting.length : null)
      if (!isStaff(me.data.role)) { setToReview(0); return }
      const stats = await api<{ escalated: number }>('/admin/stats', token)
      if (!stopped && stats.ok) setToReview(stats.data.escalated)
    }
    // Swap the token for a new one before it runs out. A refusal signs the person out
    // through the session guard; a server fault must not, so it is simply tried again.
    async function renew() {
      if (minutesLeft(token!) >= 30) return
      const r = await api<{ access_token: string }>('/auth/refresh', token, { method: 'POST' })
      if (!stopped && r.ok) signIn(r.data.access_token)
    }
    const check = () => { sync(); renew() }
    check()
    const id = setInterval(check, 120_000)
    window.addEventListener('focus', check)
    return () => { stopped = true; clearInterval(id); window.removeEventListener('focus', check) }
  }, [token])

  // Any call that finds the session dead signs the person out and says why.
  useEffect(() => {
    const onEnded = (e: Event) => signedOut((e as CustomEvent<SessionEndReason>).detail === 'deactivated'
      ? 'Your account has been turned off. Ask an admin in your organisation to turn it back on.'
      : 'Your session has ended. Sign in again to carry on.')
    window.addEventListener(SESSION_ENDED_EVENT, onEnded)
    return () => window.removeEventListener(SESSION_ENDED_EVENT, onEnded)
  }, [signedOut])

  // /health/deep also checks the database, the document index and the AI settings.
  useEffect(() => {
    if (!token) return
    let stopped = false
    const check = () => api('/health/deep', null).then((r) => { if (!stopped) setOnline(r.ok) })
    check()
    const id = setInterval(check, 60_000)
    return () => { stopped = true; clearInterval(id) }
  }, [token])

  const dismiss = useCallback((id: number) => {
    setToasts((p) => p.map((t) => (t.id === id ? { ...t, leaving: true } : t)))
    setTimeout(() => setToasts((p) => p.filter((t) => t.id !== id)), 200)
  }, [])
  const notify = useCallback<Notify>((message, variant = 'info') => {
    const id = ++lastToast
    setToasts((p) => [...p.slice(-2), { id, message, variant }])
    setTimeout(() => dismiss(id), variant === 'error' ? 9000 : 4500)
  }, [dismiss])

  function signIn(newToken: string) {
    const next = authFromToken(newToken)
    saveAuth(next)
    setAuth(next)
    setNotice(null)
  }

  function signOut() {
    // End the session on the server too, or it would stay valid until it expires.
    if (token) api('/auth/logout', token, { method: 'POST' })
    signedOut(null)
    go('/')
  }

  async function send(text: string, image: string | null) {
    setSendError(null)
    setSending(true)
    const r = await api<{ ticket_id: string }>('/tickets', token, {
      method: 'POST', json: { text, image_b64: image }, fallback: 'Your request could not be sent. Try again.',
    })
    setSending(false)
    if (!r.ok) { setSendError(r.error); return }
    clearDraft()
    setPrefill((p) => ({ text: '', n: p.n + 1 }))
    setSent({ id: r.data.ticket_id, text })
    go(`/request/${r.data.ticket_id}`)
  }

  function startWith(text: string) {
    setPrefill((p) => ({ text, n: p.n + 1 }))
    setSendError(null)
    go('/')
  }

  const staff = isStaff(auth?.role)
  const sections = sectionsFor(auth?.role ?? '')
  const wanted: View = isView(route[0]) ? route[0] : route[0] === 'account' ? 'profile' : 'new'
  const view: View = (wanted === 'admin' && !staff) || (wanted === 'request' && !route[1]) ? 'new' : wanted
  const section: AdminSection = sections.find((s) => s.key === route[1])?.key ?? 'overview'
  const title = {
    new: 'New request', request: 'Your request', tickets: 'My tickets', approvals: 'Approvals', profile: 'My profile',
    admin: sections.find((s) => s.key === section)!.label,
  }[view]

  // A new page starts at the top, names itself in the tab, and takes the keyboard focus.
  const page = auth ? `${view}/${view === 'admin' ? section : view === 'request' ? route[1] : ''}` : 'sign-in'
  const lastPage = useRef(page)
  useEffect(() => {
    document.title = auth ? `${title} | NeuraDesk` : 'Sign in | NeuraDesk'
    if (lastPage.current === page) return
    lastPage.current = page
    window.scrollTo(0, 0)
    if (view !== 'new') mainRef.current?.focus({ preventScroll: true })
  }, [page, title, auth, view])

  if (!auth) return <LoginForm key={notice ?? ''} onLogin={signIn} notice={notice} />

  const nav: { view: View; href: string; label: string; short: string; icon: IconName; count?: number }[] = [
    { view: 'new', href: '#/', label: 'New request', short: 'New', icon: 'pencil' },
    { view: 'tickets', href: '#/tickets', label: 'My tickets', short: 'Tickets', icon: 'ticket' },
    ...(toApprove !== null || view === 'approvals'
      ? [{ view: 'approvals' as View, href: '#/approvals', label: 'Approvals', short: 'Approve', icon: 'check' as IconName, count: toApprove ?? 0 }] : []),
  ]

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[256px_minmax(0,1fr)]">
      <a href="#main" onClick={(e) => { e.preventDefault(); mainRef.current?.focus() }}
        className="sr-only z-50 rounded-lg bg-white px-4 py-2 font-semibold focus:not-sr-only focus:fixed focus:left-4 focus:top-4">Skip to content</a>

      {/* Desktop sidebar */}
      <aside className="on-dark midnight sticky top-0 hidden h-dvh flex-col text-white lg:flex">
        <a href="#/" className="flex items-center gap-3 rounded-lg px-5 pb-6 pt-6">
          <Logo />
          <span className="min-w-0">
            <span className="heading block text-lg leading-tight">NeuraDesk</span>
            {auth.orgName && <span className="block truncate text-sm text-white/70">{auth.orgName}</span>}
          </span>
        </a>
        <nav aria-label="Main" className="flex-1 space-y-1 overflow-y-auto px-3">
          {nav.map((n) => <NavLink key={n.view} {...n} active={view === n.view} />)}
          {staff && (
            <>
              <p className="px-3 pb-1 pt-6 text-sm text-white/60">Run the helpdesk</p>
              {sections.map((s) => (
                <NavLink key={s.key} href={`#/admin/${s.key}`} icon={s.icon} label={s.label}
                  active={view === 'admin' && section === s.key} count={s.key === 'overview' ? toReview : undefined} />
              ))}
            </>
          )}
        </nav>
        {!online && (
          <p role="status" className="mx-3 mb-2 flex items-center gap-2 rounded-lg bg-white/10 px-3 py-2 text-sm">
            <Icon name="warning" className="h-4 w-4" /> Service not responding
          </p>
        )}
        <div className="flex items-center gap-1 border-t border-white/10 p-3">
          <a href="#/profile" aria-current={view === 'profile' ? 'page' : undefined} aria-label="My profile"
            className={`flex min-w-0 flex-1 items-center gap-3 rounded-lg px-2 py-2 transition-colors ${view === 'profile' ? 'bg-white text-brand-900' : 'hover:bg-white/10'}`}>
            <Avatar first={auth.firstName} last={auth.lastName} email={auth.email} className="h-9 w-9 text-sm" />
            <span className="min-w-0 leading-tight">
              <span className="block truncate text-[15px] font-semibold">{[auth.firstName, auth.lastName].filter(Boolean).join(' ') || auth.email}</span>
              <span className={`block text-sm ${view === 'profile' ? 'text-ink-mute' : 'text-white/70'}`}>My profile</span>
            </span>
          </a>
          <button type="button" onClick={signOut} aria-label="Sign out" title="Sign out" className="flex h-11 w-11 flex-shrink-0 items-center justify-center rounded-lg text-white/80 hover:bg-white/10 hover:text-white">
            <Icon name="signOut" />
          </button>
        </div>
      </aside>

      <div className="min-w-0">
        {/* Phone header */}
        <header className="on-dark flex items-center midnight gap-3 px-4 py-3 text-white lg:hidden">
          <Logo className="h-8 w-8" />
          <span className="heading">NeuraDesk</span>
          {auth.orgName && <span className="ml-auto truncate text-sm text-white/70">{auth.orgName}</span>}
        </header>

        {actions === 'demo' && (
          <p role="note" className="border-b border-brass-200 bg-brass-50 px-4 py-2.5 text-center text-sm font-medium text-brass-700">
            <strong className="font-semibold">Demo mode.</strong> Password resets, access, leave and account changes are only simulated.
          </p>
        )}

        <main ref={mainRef} id="main" tabIndex={-1} className="mx-auto max-w-[1120px] px-4 pb-32 pt-7 outline-none sm:px-8 lg:px-12 lg:pb-16 lg:pt-12">
          {view === 'request' ? (
            <AgentTimeline key={route[1]} ticketId={route[1]} token={auth.token} sentText={sent?.id === route[1] ? sent.text : undefined}
              onNew={startWith} onToast={notify} />
          ) : view === 'admin' ? (
            <AdminDashboard token={auth.token} section={section} role={auth.role} filter={route[2]} currentUserId={auth.userId} onToast={notify} onReviewCount={setToReview} />
          ) : view === 'approvals' ? (
            <Approvals token={auth.token} onToast={notify} onCount={setToApprove} />
          ) : view === 'tickets' ? (
            <TicketHistory token={auth.token} filter={route[1] === 'status' ? route[2] : 'all'} openId={route[1] !== 'status' ? route[1] : undefined}
              onRetry={startWith} onToast={notify} />
          ) : view === 'profile' ? (
            <Profile auth={auth} onToast={notify} onPasswordChanged={signIn} onSignOut={signOut}
              onProfileUpdated={(firstName, lastName) => {
                const next = { ...auth, firstName, lastName }
                saveAuth(next)
                setAuth(next)
              }} />
          ) : (
            <div className="grid grid-cols-1 gap-x-12 gap-y-10 xl:grid-cols-[minmax(0,1fr)_320px]">
              <div className="min-w-0">
                <NeedsActionBanner token={auth.token} />
                <TicketForm key={prefill.n} name={auth.firstName} online={online} initialText={prefill.text} onSubmit={send} isSubmitting={sending} error={sendError} />
              </div>
              <aside aria-label="Your tickets and what happens to a request" className="space-y-10 md:grid md:grid-cols-2 md:gap-10 md:space-y-0 xl:block xl:space-y-10">
                <RecentTickets token={auth.token} />
                <WhatHappens actions={actions} />
              </aside>
            </div>
          )}
        </main>

        {/* Phone tab bar */}
        <nav aria-label="Main" className="pb-safe fixed inset-x-0 bottom-0 z-20 flex border-t border-line bg-white lg:hidden">
          {[...nav,
            ...(staff ? [{ view: 'admin' as View, href: '#/admin/overview', label: 'Run the helpdesk', short: 'Helpdesk', icon: 'shield' as IconName, count: toReview }] : []),
            { view: 'profile' as View, href: '#/profile', label: 'My profile', short: 'Profile', icon: 'person' as IconName, count: 0 },
          ].map((n) => (
            <a key={n.view} href={n.href} aria-label={n.label} aria-current={view === n.view ? 'page' : undefined}
              className={`relative flex min-h-[60px] flex-1 flex-col items-center justify-center gap-0.5 text-[13px] font-semibold ${view === n.view ? 'text-brand-700' : 'text-ink-mute'}`}>
              <Icon name={n.icon} className="h-6 w-6" weight={view === n.view ? 2 : 1.6} />
              {n.short}
              {n.count ? <span className="absolute left-1/2 top-1 ml-1.5"><Count n={n.count} urgent /></span> : null}
            </a>
          ))}
        </nav>
      </div>

      <Toasts toasts={toasts} onDismiss={dismiss} />
    </div>
  )
}
