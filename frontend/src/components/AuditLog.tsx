import { useCallback, useEffect, useState } from 'react'
import { apiError } from '../lib/errors'
import { CATEGORY_LABEL, statusMeta } from '../lib/tickets'
import { audienceLabel, type Audience } from './AudiencePicker'

interface AuditEvent {
  id: number
  actor_email: string
  action: string
  target: string | null
  detail: Record<string, unknown>
  created_at: string
}

const PAGE = 50

const FILTERS: { label: string; value: string }[] = [
  { label: 'Everything', value: '' },
  { label: 'Actions by NeuraDesk', value: 'action.' },
  { label: 'Tickets', value: 'ticket.' },
  { label: 'People', value: 'member.' },
  { label: 'Documents', value: 'kb.' },
  { label: 'Invites', value: 'invite' },
  { label: 'Settings', value: 'settings.' },
  { label: 'Sign-ins', value: 'sign_in' },
  { label: 'Passwords', value: 'password.' },
]

const SETTING: Record<string, string> = {
  api_url: 'IT/HR system address', api_secret: 'IT/HR system password',
  slack_webhook_url: 'Slack alerts', support_email: 'support email',
}

/** One entry as a sentence that follows the person's name. */
function describe(e: AuditEvent): string {
  const d = e.detail
  const who = e.target ?? 'someone'
  const request = CATEGORY_LABEL[String(d.intent)]?.toLowerCase() ?? 'a request'
  switch (e.action) {
    case 'account.created': return `joined as ${d.role === 'admin' ? 'an admin' : 'a member'}`
    case 'sign_in': return `signed in${d.ip ? ` from ${d.ip}` : ''}`
    case 'sign_in.locked': return 'was locked out after too many wrong passwords'
    case 'password.changed': return 'changed their password'
    case 'password.reset': return 'reset their password by email'
    case 'settings.changed': return `changed settings: ${((d.fields as string[]) ?? []).map((f) => SETTING[f] ?? f).join(', ')}`
    case 'invite_code.regenerated': return 'replaced the company invite code'
    case 'invite.created': return `created an invite${e.target ? ` (${e.target})` : ''}`
    case 'invite.revoked': return `revoked an invite${e.target ? ` (${e.target})` : ''}`
    case 'member.role': return `made ${who} ${d.after === 'admin' ? 'an admin' : 'a member'}`
    case 'member.team': return d.after ? `put ${who} in team ${d.after}` : `removed ${who} from team ${d.before}`
    case 'member.access': return d.after === 'active' ? `reactivated ${who}` : `deactivated ${who}`
    case 'kb.added': return `added the document “${who}” for ${audienceText(d)}`
    case 'kb.audience': return `changed who can use “${who}” to ${audienceText(d)}`
    case 'kb.deleted': return `deleted the document “${who}”`
    case 'ticket.updated': return `set a ticket from ${who} to ${statusMeta(String(d.status)).label.toLowerCase()}${d.replied ? ' and replied' : ''}`
    case 'ticket.comment': return `wrote a note on a ticket from ${who}`
    case 'action.done': return `carried out a request for ${who}: ${request}`
    case 'action.confirmed': return `confirmed their request: ${request}`
    case 'action.cancelled': return `cancelled their request: ${request}`
    default: return e.action
  }
}

function asAudience(d: Record<string, unknown>): Audience {
  return { audience: (d.audience as Audience['audience']) ?? 'everyone', teams: (d.teams as string[]) ?? [] }
}

/** "Only HR" → "only HR": team names keep their capitals. */
function audienceText(d: Record<string, unknown>): string {
  const label = audienceLabel(asAudience(d))
  return label[0].toLowerCase() + label.slice(1)
}

/** Who did what in the organisation, newest first. Read-only by design. */
export default function AuditLog({ token }: { token: string }) {
  const [events, setEvents] = useState<AuditEvent[]>([])
  const [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(0)
  const [action, setAction] = useState('')
  const [query, setQuery] = useState('')
  const [q, setQ] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const t = setTimeout(() => { setQ(query.trim()); setOffset(0) }, 300)
    return () => clearTimeout(t)
  }, [query])

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const params = new URLSearchParams({ limit: String(PAGE), offset: String(offset) })
      if (action) params.set('action', action)
      if (q) params.set('q', q)
      const r = await fetch(`/admin/audit?${params}`, { headers: { Authorization: `Bearer ${token}` } })
      const body = await r.json().catch(() => null)
      if (!r.ok) { setError(apiError(body, 'Could not load the activity.')); return }
      setEvents(body.events)
      setTotal(body.total)
    } catch {
      setError('Can’t reach NeuraDesk — check your connection and try again.')
    } finally {
      setLoading(false)
    }
  }, [token, action, q, offset])

  useEffect(() => { load() }, [load])

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="search" value={query} onChange={(e) => setQuery(e.target.value)} maxLength={200}
          placeholder="Search by person or document" aria-label="Search activity"
          className="min-w-0 flex-1 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm placeholder-slate-500 focus:border-indigo-400 focus:outline-none focus:ring-2 focus:ring-indigo-100 sm:max-w-xs"
        />
        <select
          value={action} onChange={(e) => { setAction(e.target.value); setOffset(0) }} aria-label="Kind of activity"
          className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-medium text-slate-700 focus:outline-none focus:ring-2 focus:ring-indigo-500"
        >
          {FILTERS.map((f) => <option key={f.label} value={f.value}>{f.label}</option>)}
        </select>
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-600">
          {error} <button onClick={load} className="font-semibold underline">Try again</button>
        </p>
      ) : loading && !events.length ? (
        <div className="h-48 animate-pulse rounded-2xl border border-slate-200 bg-white" />
      ) : events.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-10 text-center">
          <p className="font-semibold text-slate-800">{q || action ? 'Nothing matches' : 'No activity yet'}</p>
          <p className="mt-1 text-sm text-slate-500">Changes by admins, sign-ins and actions by NeuraDesk appear here.</p>
        </div>
      ) : (
        <ul className={`divide-y divide-slate-100 overflow-hidden rounded-2xl border border-slate-200 bg-white ${loading ? 'opacity-60' : ''}`}>
          {events.map((e) => (
            <li key={e.id} className="flex flex-col gap-0.5 px-5 py-3 sm:flex-row sm:items-baseline sm:justify-between sm:gap-4">
              <p className="min-w-0 break-words text-sm text-slate-600">
                <span className="font-semibold text-slate-900">{e.actor_email}</span> {describe(e)}
              </p>
              <time dateTime={e.created_at} className="flex-shrink-0 text-xs text-slate-500">
                {new Date(e.created_at).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}
              </time>
            </li>
          ))}
        </ul>
      )}

      {total > PAGE && (
        <div className="flex items-center justify-between">
          <span className="text-xs text-slate-500">{offset + 1}–{Math.min(offset + PAGE, total)} of {total}</span>
          <div className="flex gap-2">
            <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))} className="rounded-lg border border-slate-200 px-3.5 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-50 disabled:opacity-40">← Newer</button>
            <button disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)} className="rounded-lg border border-slate-200 px-3.5 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-50 disabled:opacity-40">Older →</button>
          </div>
        </div>
      )}
    </div>
  )
}
