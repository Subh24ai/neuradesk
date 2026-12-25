import { useCallback, useEffect, useRef, useState } from 'react'
import type { Notify } from '../../App'
import { api } from '../../lib/api'
import { go } from '../../lib/route'
import { categoryLabel } from '../../lib/tickets'
import { relativeTime } from '../../lib/time'
import { Button, Empty, Filters, Icon, Loading, Notice, Pager, SearchBox, Status } from '../ui'
import Due from './Due'
import ResolvePanel from './ResolvePanel'
import type { Staff, Stats, TicketRow } from './types'
import { useOpenTicket } from './useOpenTicket'

const LIMIT = 20

const FILTERS: { key: string; label: string; statuses: string[]; param?: [string, string]; count: (s: Stats) => number }[] = [
  { key: 'all', label: 'All', statuses: [], count: (s) => s.total },
  { key: 'review', label: 'Needs your team', statuses: ['escalated'], count: (s) => s.escalated },
  { key: 'overdue', label: 'Overdue', statuses: ['escalated'], param: ['overdue', 'true'], count: (s) => s.overdue },
  { key: 'mine', label: 'Assigned to me', statuses: ['escalated'], param: ['assigned', 'me'], count: (s) => s.mine },
  { key: 'approval', label: 'Waiting for approval', statuses: ['awaiting_approval'], count: (s) => s.awaiting_approval },
  { key: 'waiting', label: 'Waiting for employee', statuses: ['awaiting_confirmation', 'awaiting_details'], count: (s) => s.awaiting_confirmation + s.awaiting_details },
  { key: 'progress', label: 'Working on it', statuses: ['pending', 'processing'], count: (s) => s.pending + s.processing },
  { key: 'resolved', label: 'Resolved', statuses: ['resolved'], count: (s) => s.resolved },
  { key: 'failed', label: 'Failed', statuses: ['failed'], count: (s) => s.failed },
  { key: 'cancelled', label: 'Cancelled', statuses: ['cancelled'], count: (s) => s.cancelled },
  { key: 'rejected', label: 'Not approved', statuses: ['rejected'], count: (s) => s.rejected },
]

// The same statuses, worded for the support team.
const STATUS_LABEL: Record<string, string> = { escalated: 'Needs your team', awaiting_confirmation: 'Waiting for employee', awaiting_details: 'Waiting for employee' }

export default function AllTickets({ token, stats, staff, knownTeams, filter: wanted, version, onToast, onChanged }: {
  token: string; stats: Stats | null; staff: Staff[]; knownTeams: string[]; filter?: string; version: number; onToast: Notify; onChanged: () => void
}) {
  const filter = FILTERS.find((f) => f.key === wanted) ?? FILTERS[0]
  const [tickets, setTickets] = useState<TicketRow[]>([])
  const [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(0)
  const [query, setQuery] = useState('')
  const [q, setQ] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const { rows, openId, toggle, close } = useOpenTicket(tickets)
  const latest = useRef(0)

  useEffect(() => { const id = setTimeout(() => setQ(query.trim()), 300); return () => clearTimeout(id) }, [query])

  const load = useCallback(async (at: number, silent = false) => {
    const mine = ++latest.current
    if (!silent) { setLoading(true); setError(null) }
    const params = new URLSearchParams({ limit: String(LIMIT), offset: String(at) })
    if (filter.statuses.length) params.set('status', filter.statuses.join(','))
    if (filter.param) params.set(...filter.param)
    if (q) params.set('q', q)
    const r = await api<{ tickets: TicketRow[]; total: number }>(`/admin/tickets?${params}`, token)
    if (mine !== latest.current) return // a newer search or filter is on its way
    if (r.ok) {
      if (!r.data.tickets.length && at > 0) { load(Math.max(0, at - LIMIT), silent); return }
      setTickets(r.data.tickets)
      setTotal(r.data.total)
      setOffset(at)
      setError(null)
    } else if (!silent) setError(r.error)
    setLoading(false)
  }, [token, filter, q])

  useEffect(() => { close(); load(0) }, [load]) // eslint-disable-line react-hooks/exhaustive-deps
  const firstVersion = useRef(version)
  useEffect(() => { if (version !== firstVersion.current) load(offset, true) }, [version]) // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <>
      <div className="mb-5 space-y-3">
        <SearchBox label="Search tickets" value={query} onChange={setQuery} placeholder="Search by request, reply or employee email" />
        <Filters label="Show" value={filter.key} onChange={(k) => go(`/admin/tickets${k === 'all' ? '' : `/${k}`}`)}
          options={FILTERS.filter((f) => f.key === 'all' || f === filter || (stats && f.count(stats) > 0))
            .map((f) => ({ key: f.key, label: f.label, count: stats ? f.count(stats) : undefined, urgent: f.key === 'review' || f.key === 'overdue' }))} />
      </div>
      {error ? <Notice tone="error" action={<Button variant="secondary" small onClick={() => load(offset)}>Try again</Button>}>{error}</Notice>
        : loading ? <Loading /> : rows.length === 0 ? (
          q || filter.key !== 'all'
            ? <Empty icon="search" title={q ? `Nothing matches “${q}”` : 'No tickets in this view'} action={<Button variant="secondary" onClick={() => { setQuery(''); setQ(''); go('/admin/tickets') }}>Show all tickets</Button>} />
            : <Empty icon="ticket" title="No tickets yet">Requests for your team appear here.</Empty>
        ) : (
          <ul className="panel divide-y divide-line overflow-hidden">
            {rows.map((t) => {
              const isOpen = openId === t.ticket_id
              return (
                <li key={t.ticket_id}>
                  <button type="button" onClick={() => toggle(t)} aria-expanded={isOpen} className="flex w-full items-start gap-4 px-5 py-4 text-left transition-colors hover:bg-mist/70 sm:px-6">
                    <span className="min-w-0 flex-1">
                      <span className={`block font-semibold ${isOpen ? 'whitespace-pre-line break-words' : 'truncate'}`}>{t.raw_text ?? 'Request'}</span>
                      <span className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-0.5 text-sm text-ink-mute">
                        <span className="sm:hidden"><Status status={t.status} label={STATUS_LABEL[t.status]} /></span>
                        <span className="break-all">{t.user_email ?? 'Unknown employee'}</span>
                        {t.category && <span>{categoryLabel(t.category)}</span>}
                        <span>{relativeTime(t.created_at)}</span>
                        {t.desk === 'hr' && <span>HR</span>}
                        <Due ticket={t} />
                      </span>
                    </span>
                    <span className="hidden pt-0.5 sm:block"><Status status={t.status} label={STATUS_LABEL[t.status]} /></span>
                    <Icon name="chevron" className={`mt-1 h-4 w-4 text-ink-mute transition-transform duration-200 ${isOpen ? 'rotate-180' : ''}`} weight={2} />
                  </button>
                  {isOpen && <ResolvePanel ticket={t} staff={staff} desks={stats?.desks ?? []} knownTeams={knownTeams} token={token} onChanged={onChanged} onToast={onToast} onDone={() => { close(); onChanged() }} />}
                </li>
              )
            })}
          </ul>
        )}
      {!loading && !error && <Pager offset={offset} limit={LIMIT} total={total} onChange={(o) => { load(o); window.scrollTo(0, 0) }} newer="Newer" older="Older" />}
    </>
  )
}
