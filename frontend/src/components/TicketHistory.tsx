import { useCallback, useEffect, useRef, useState } from 'react'
import type { Notify } from '../App'
import { api } from '../lib/api'
import { PERSON_REFRESH_MS, useRefresh } from '../lib/refresh'
import { go } from '../lib/route'
import { categoryLabel, decideTicket, statusMeta, type Decision, type TicketSummary } from '../lib/tickets'
import { relativeTime } from '../lib/time'
import { Button, Empty, Filters, Icon, Loading, Notice, PageHeader, Pager, SearchBox, Status, buttonClass } from './ui'
import Feedback from './Feedback'
import Outcome from './Outcome'
import SupportMessages from './SupportMessages'

interface Props {
  token: string
  filter: string
  /** A ticket to show open, from its own address. */
  openId?: string
  /** Start a new request with this text. */
  onRetry: (text: string) => void
  onToast: Notify
}

interface Summary { total: number; by_status: Record<string, number> }

const LIMIT = 20
const REFRESH_MS = 4000

const FILTERS: { key: string; label: string; statuses: string[] }[] = [
  { key: 'all', label: 'All', statuses: [] },
  { key: 'action', label: 'Waiting for you', statuses: ['awaiting_confirmation', 'awaiting_details'] },
  { key: 'in_progress', label: 'Working on it', statuses: ['pending', 'processing'] },
  { key: 'approval', label: 'Waiting for approval', statuses: ['awaiting_approval'] },
  { key: 'resolved', label: 'Resolved', statuses: ['resolved'] },
  { key: 'escalated', label: 'With support', statuses: ['escalated'] },
  { key: 'failed', label: 'Failed', statuses: ['failed'] },
  { key: 'cancelled', label: 'Cancelled', statuses: ['cancelled'] },
  { key: 'rejected', label: 'Not approved', statuses: ['rejected'] },
]

function dateGroup(iso: string): string {
  const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const days = Math.round((midnight(new Date()) - midnight(new Date(iso))) / 86_400_000)
  return days <= 0 ? 'Today' : days === 1 ? 'Yesterday' : days < 7 ? 'Earlier this week' : 'Older'
}

/** What waits for the person first, then by day. The list arrives newest first. */
function grouped(tickets: TicketSummary[], pin: boolean): { label: string; items: TicketSummary[] }[] {
  const groups = new Map<string, TicketSummary[]>()
  const waiting = pin ? tickets.filter((t) => statusMeta(t.status).needsAction) : []
  if (waiting.length) groups.set('Waiting for you', waiting)
  for (const t of tickets) {
    if (waiting.includes(t)) continue
    const label = dateGroup(t.created_at)
    groups.set(label, [...(groups.get(label) ?? []), t])
  }
  return [...groups].map(([label, items]) => ({ label, items }))
}


function Row({ t, token, open, onToggle, onDecide, deciding, error, onRetry, onChanged }: {
  t: TicketSummary; token: string; open: boolean; onToggle: () => void
  onDecide: (d: Decision) => void; deciding: Decision | null; error: string | null; onRetry: (text: string) => void
  onChanged: (t: TicketSummary) => void
}) {
  const category = categoryLabel(t.category)
  return (
    <li>
      <button type="button" onClick={onToggle} aria-expanded={open} className="flex w-full items-start gap-4 px-5 py-4 text-left transition-colors hover:bg-mist/70 sm:px-6">
        <span className="min-w-0 flex-1">
          <span className={`block font-semibold ${open ? 'whitespace-pre-line break-words' : 'truncate'}`}>{t.raw_text ?? 'Request'}</span>
          <span className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-0.5 text-sm text-ink-mute">
            <span className="sm:hidden"><Status status={t.status} /></span>
            {category && <span>{category}</span>}
            <span>{relativeTime(t.created_at)}</span>
            {open && <span>Reference {t.ticket_id.slice(0, 8).toUpperCase()}</span>}
          </span>
        </span>
        <span className="hidden pt-0.5 sm:block"><Status status={t.status} /></span>
        <Icon name="chevron" className={`mt-1 h-4 w-4 text-ink-mute transition-transform duration-200 ${open ? 'rotate-180' : ''}`} weight={2} />
      </button>
      {open && (
        <div className="reveal px-5 pb-6 pt-2 sm:px-6">
          <div className="max-w-[68ch]">
            <Outcome ticket={t} token={token} deciding={deciding} error={error} onDecide={onDecide} onRetry={onRetry} onChanged={onChanged} />
            <Feedback ticket={t} token={token} onChanged={onChanged} />
            {/* An open question is asked above, with room for the answer. */}
            {t.status !== 'awaiting_details' && <SupportMessages ticketId={t.ticket_id} token={token} waiting={t.status === 'escalated'} />}
            {t.trace_url && (
              <a href={t.trace_url} target="_blank" rel="noreferrer" className="link mt-4 inline-flex items-center gap-1.5 text-sm">
                See how the agents worked <Icon name="external" className="h-3.5 w-3.5" weight={2} />
              </a>
            )}
          </div>
        </div>
      )}
    </li>
  )
}

export default function TicketHistory({ token, filter: wanted, openId, onRetry, onToast }: Props) {
  const filter = FILTERS.find((f) => f.key === wanted) ?? FILTERS[0]
  const [summary, setSummary] = useState<Summary | null>(null)
  const [tickets, setTickets] = useState<TicketSummary[]>([])
  const [linked, setLinked] = useState<TicketSummary | null>(null)
  const [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [q, setQ] = useState('')
  const [open, setOpen] = useState<string | null>(openId ?? null)
  const [deciding, setDeciding] = useState<{ id: string; d: Decision } | null>(null)
  const [decideError, setDecideError] = useState<{ id: string; message: string } | null>(null)
  const latest = useRef(0)

  useEffect(() => {
    const id = setTimeout(() => setQ(query.trim()), 300)
    return () => clearTimeout(id)
  }, [query])

  const loadSummary = useCallback(async () => {
    const r = await api<Summary>('/tickets/summary', token)
    if (r.ok) setSummary(r.data)
  }, [token])

  const load = useCallback(async (at: number, silent = false) => {
    const mine = ++latest.current
    if (!silent) { setLoading(true); setError(null) }
    const params = new URLSearchParams({ limit: String(LIMIT), offset: String(at) })
    if (filter.statuses.length) params.set('status', filter.statuses.join(','))
    if (q) params.set('q', q)
    const r = await api<{ tickets: TicketSummary[]; total: number }>(`/tickets/?${params}`, token)
    if (mine !== latest.current) return // a newer search or filter is on its way
    if (r.ok) {
      // The page may have emptied, for example after deciding on its last ticket.
      if (!r.data.tickets.length && at > 0) { load(Math.max(0, at - LIMIT), silent); return }
      setTickets(r.data.tickets)
      setTotal(r.data.total)
      setOffset(at)
      setError(null)
    } else if (!silent) setError(r.error)
    setLoading(false)
  }, [token, filter, q])

  useEffect(() => { loadSummary() }, [loadSummary])
  useEffect(() => { load(0) }, [load])

  // Opened by its own address: fetch the ticket if it isn't in the list on screen.
  useEffect(() => {
    setLinked(null)
    if (!openId) return
    setOpen(openId)
    let stopped = false
    api<TicketSummary>(`/tickets/${openId}`, token).then((r) => {
      if (stopped) return
      if (r.ok) setLinked(r.data)
      else if (r.status === 404) onToast('We can’t find that ticket.', 'error')
    })
    return () => { stopped = true }
  }, [openId, token, onToast])

  // Came to review what needs an OK: open the first one.
  const firstId = filter.key === 'action' ? tickets[0]?.ticket_id : undefined
  useEffect(() => { if (firstId) setOpen(firstId) }, [firstId])

  const count = (f: typeof filter) => (!summary ? 0 : f.key === 'all' ? summary.total : f.statuses.reduce((n, s) => n + (summary.by_status[s] ?? 0), 0))
  const has = (test: 'inProgress' | 'waitsForPerson') => Object.entries(summary?.by_status ?? {}).some(([s, n]) => n > 0 && statusMeta(s)[test])
  const working = has('inProgress')
  const waitingForPerson = has('waitsForPerson')
  useRefresh(() => {
    loadSummary()
    load(offset, true)
    if (linked) api<TicketSummary>(`/tickets/${linked.ticket_id}`, token).then((r) => { if (r.ok) setLinked((l) => (l?.ticket_id === r.data.ticket_id ? r.data : l)) })
  }, working ? REFRESH_MS : waitingForPerson ? PERSON_REFRESH_MS : null)

  /** The server's new version of a ticket, shown at once. */
  function changed(t: TicketSummary) {
    setTickets((p) => p.map((x) => (x.ticket_id === t.ticket_id ? t : x)))
    setLinked((l) => (l?.ticket_id === t.ticket_id ? t : l))
    loadSummary()
  }

  async function decide(id: string, d: Decision) {
    setDeciding({ id, d })
    setDecideError(null)
    const r = await decideTicket(id, token, d)
    setDeciding(null)
    if (!r.ok) { setDecideError({ id, message: r.error }); return }
    onToast(d === 'cancel' ? 'Request cancelled. Nothing was changed.' : 'Thanks. We’re taking care of it.', 'success')
    setLinked((l) => (l?.ticket_id === id ? r.data : l))
    loadSummary()
    load(offset, true)
  }

  const header = (
    <PageHeader title="My tickets" actions={<a href="#/" className={buttonClass()}><Icon name="plus" className="h-4 w-4" weight={2} />New request</a>}>
      Every request you’ve sent, and where it stands.
    </PageHeader>
  )

  if (summary?.total === 0) return (
    <>
      {header}
      <Empty icon="inbox" title="Nothing here yet" action={
        <>
          <a href="#/" className={buttonClass()}>Send your first request</a>
          <Button variant="secondary" onClick={() => onRetry('What is our policy on [topic]?')}>Ask about a policy</Button>
        </>
      }>
        Send an IT or HR request and follow it here until it’s done.
      </Empty>
    </>
  )

  const extra = linked && filter.key === 'all' && !q && !tickets.some((t) => t.ticket_id === linked.ticket_id) ? [linked] : []
  return (
    <>
      {header}
      <div className="mb-5 space-y-3">
        <SearchBox label="Search your tickets" value={query} onChange={setQuery} placeholder="Search your tickets" />
        <Filters label="Show" value={filter.key} onChange={(k) => go(k === 'all' ? '/tickets' : `/tickets/status/${k}`)}
          options={FILTERS.filter((f) => f.key === 'all' || f === filter || count(f) > 0).map((f) => ({ key: f.key, label: f.label, count: count(f), urgent: f.key === 'action' }))} />
      </div>

      {error && <div className="mb-5"><Notice tone="error" action={<Button variant="secondary" small onClick={() => { loadSummary(); load(offset) }}>Try again</Button>}>{error}</Notice></div>}

      {loading ? <Loading /> : !tickets.length && !extra.length ? (!error && (
        <Empty icon="search" title={q ? `Nothing matches “${q}”` : 'No tickets in this view'}
          action={<Button variant="secondary" onClick={() => { setQuery(''); setQ(''); go('/tickets') }}>Show all tickets</Button>} />
      )) : (
        <div className="space-y-7">
          {[...(extra.length ? [{ label: 'The ticket you opened', items: extra }] : []), ...grouped(tickets, filter.key === 'all')].map(({ label, items }) => (
            <section key={label} aria-label={label}>
              <h2 className={`mb-2 text-sm font-semibold ${label === 'Waiting for you' ? 'text-brass-700' : 'text-ink-mute'}`}>{label}</h2>
              <ul className="panel divide-y divide-line overflow-hidden">
                {items.map((t) => (
                  <Row key={t.ticket_id} t={t} token={token} open={open === t.ticket_id} onToggle={() => setOpen(open === t.ticket_id ? null : t.ticket_id)}
                    onDecide={(d) => decide(t.ticket_id, d)} deciding={deciding?.id === t.ticket_id ? deciding.d : null}
                    error={decideError?.id === t.ticket_id ? decideError.message : null} onRetry={onRetry} onChanged={changed} />
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}
      {!loading && <Pager offset={offset} limit={LIMIT} total={total} onChange={(o) => { load(o); window.scrollTo(0, 0) }} newer="Newer" older="Older" />}
    </>
  )
}
