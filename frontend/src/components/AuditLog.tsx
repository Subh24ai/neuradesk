import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import { CATEGORY_LABEL, DESK_LABEL, PRIORITY_LABEL, ROLE_LABEL, statusMeta } from '../lib/tickets'
import { audienceLabel, type Audience } from './AudiencePicker'
import { Button, Empty, Loading, Notice, Pager, SearchBox } from './ui'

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
  { label: 'Approvals', value: 'approval.' },
  { label: 'Tickets', value: 'ticket.' },
  { label: 'People', value: 'member.' },
  { label: 'Documents', value: 'kb.' },
  { label: 'Invites', value: 'invite' },
  { label: 'Settings', value: 'settings.' },
  { label: 'Deleted data', value: 'retention.' },
  { label: 'Sign-ins', value: 'sign_in' },
  { label: 'Passwords', value: 'password.' },
]

const SETTING: Record<string, string> = {
  api_url: 'IT/HR system address', api_secret: 'IT/HR system password or token',
  slack_webhook_url: 'Slack alerts', support_email: 'support email',
  auto_approve_leave_days: 'leave without approval', auto_approve_access: 'access without approval',
  approval_timeout_hours: 'time to approve', response_hours: 'response targets',
  keep_screenshots_days: 'how long screenshots are kept', keep_tickets_days: 'how long closed tickets are kept',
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
    case 'invite_code.regenerated': return 'replaced the organisation’s invite code'
    case 'invite.created': return `created an invite${e.target ? ` (${e.target})` : ''}`
    case 'invite.revoked': return `withdrew an invite${e.target ? ` (${e.target})` : ''}`
    case 'member.role': return `changed the role of ${who} to ${ROLE_LABEL[String(d.after)] ?? d.after}`
    case 'member.team': return d.after ? `put ${who} in team ${d.after}` : `removed ${who} from team ${d.before}`
    case 'member.manager': return d.after ? `made ${d.after} the manager of ${who}` : `removed ${d.before} as manager of ${who}`
    case 'member.access': return d.after === 'active' ? `reactivated ${who}` : `deactivated ${who}`
    case 'kb.added': return `added the document “${who}” for ${audienceText(d)}`
    case 'kb.audience': return `changed who can use “${who}” to ${audienceText(d)}`
    case 'kb.deleted': return `deleted the document “${who}”`
    case 'ticket.updated': return `set a ticket from ${who} to ${statusMeta(String(d.status)).label.toLowerCase()}${d.replied ? ' and replied' : ''}`
    case 'ticket.comment': return `sent a message on a ticket from ${who}`
    case 'ticket.note': return `wrote a private note on a ticket from ${who}`
    case 'ticket.sorted': return `changed a ticket from ${who}: ${sorted(d)}`
    case 'ticket.no_answer': return `closed a request from ${who}: our question wasn’t answered`
    case 'action.retried': return `tried a request for ${who} again: ${request}`
    case 'ticket.assigned': return e.target ? `assigned a ticket to ${who}` : 'took a ticket away from its assignee'
    case 'ticket.reopened': return 'reopened their ticket'
    case 'ticket.overdue': return 'reminded the team of an overdue ticket'
    case 'approval.asked': return `asked for approval${e.target ? ` from ${who}` : ''}: ${request}`
    case 'approval.approved': return `approved a request from ${who}: ${request}`
    case 'approval.rejected': return `rejected a request from ${who}: ${request}`
    case 'approval.auto': return `let a request from ${who} through without approval, by your rules: ${request}`
    case 'approval.passed_on': return 'passed a request on to HR or the admins: the manager didn’t decide in time'
    case 'approval.expired': return 'passed a request to the support team: nobody decided in time'
    case 'retention.deleted': return `deleted old data: ${[d.tickets && `${d.tickets} tickets`, d.screenshots && `${d.screenshots} screenshots`].filter(Boolean).join(' and ')}`
    case 'action.done': return `carried out a request for ${who}: ${request}`
    case 'action.confirmed': return `confirmed their request: ${request}`
    case 'action.cancelled': return `cancelled their request: ${request}`
    default: return e.action
  }
}

/** "kind to Leave, team to HR" */
function sorted(d: Record<string, unknown>): string {
  const names: [string, string, Record<string, string>][] = [['category', 'kind', CATEGORY_LABEL], ['priority', 'priority', PRIORITY_LABEL], ['desk', 'team', DESK_LABEL]]
  return names.filter(([key]) => Array.isArray(d[key])).map(([key, label, words]) => { const to = String((d[key] as unknown[])[1]); return `${label} to ${words[to] ?? to}` }).join(', ')
}

function asAudience(d: Record<string, unknown>): Audience {
  return { audience: (d.audience as Audience['audience']) ?? 'everyone', teams: (d.teams as string[]) ?? [] }
}

/** "Only HR" → "only HR": team names keep their capitals. */
function audienceText(d: Record<string, unknown>): string {
  const label = audienceLabel(asAudience(d))
  return label[0].toLowerCase() + label.slice(1)
}

/** Events under the day they happened; they arrive newest first. */
function byDay(events: AuditEvent[]): { day: string; items: AuditEvent[] }[] {
  const days = new Map<string, AuditEvent[]>()
  for (const e of events) {
    const day = new Date(e.created_at).toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
    days.set(day, [...(days.get(day) ?? []), e])
  }
  return [...days].map(([day, items]) => ({ day, items }))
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

  const latest = useRef(0)
  const load = useCallback(async () => {
    const mine = ++latest.current
    setLoading(true)
    setError(null)
    const params = new URLSearchParams({ limit: String(PAGE), offset: String(offset) })
    if (action) params.set('action', action)
    if (q) params.set('q', q)
    const r = await api<{ events: AuditEvent[]; total: number }>(`/admin/audit?${params}`, token, { fallback: 'The activity could not be loaded.' })
    if (mine !== latest.current) return // a newer search or filter is on its way
    if (r.ok) { setEvents(r.data.events); setTotal(r.data.total) } else setError(r.error)
    setLoading(false)
  }, [token, action, q, offset])

  useEffect(() => { load() }, [load])

  return (
    <>
      <div className="mb-5 flex flex-col gap-3 sm:flex-row">
        <SearchBox label="Search activity" value={query} onChange={setQuery} placeholder="Search by person or document" />
        <select value={action} onChange={(e) => { setAction(e.target.value); setOffset(0) }} aria-label="Kind of activity" className="field sm:w-56">
          {FILTERS.map((f) => <option key={f.label} value={f.value}>{f.label}</option>)}
        </select>
      </div>

      {error ? <Notice tone="error" action={<Button variant="secondary" small onClick={load}>Try again</Button>}>{error}</Notice>
        : loading && !events.length ? <Loading />
        : events.length === 0 ? (
          q || action
            ? <Empty icon="search" title="Nothing matches" action={<Button variant="secondary" onClick={() => { setQuery(''); setQ(''); setAction(''); setOffset(0) }}>Show all activity</Button>} />
            : <Empty icon="clock" title="No activity yet">Sign-ins, changes by admins and actions by NeuraDesk appear here.</Empty>
        ) : (
          <div className={`panel overflow-hidden transition-opacity ${loading ? 'opacity-60' : ''}`}>
            {byDay(events).map(({ day, items }) => (
              <section key={day} aria-label={day}>
                <h2 className="border-b border-line bg-mist/70 px-5 py-2 text-sm font-semibold text-ink-mute sm:px-6">{day}</h2>
                <ul className="divide-y divide-line border-b border-line last:border-b-0">
                  {items.map((e) => (
                    <li key={e.id} className="flex items-baseline gap-4 px-5 py-3 sm:px-6">
                      <time dateTime={e.created_at} className="w-[68px] flex-shrink-0 whitespace-nowrap text-sm text-ink-mute">
                        {new Date(e.created_at).toLocaleTimeString(undefined, { timeStyle: 'short' })}
                      </time>
                      <p className="min-w-0 break-words text-ink-soft"><span className="font-semibold text-ink">{e.actor_email}</span> {describe(e)}</p>
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </div>
        )}
      {!error && <Pager offset={offset} limit={PAGE} total={total} onChange={(o) => { setOffset(o); window.scrollTo(0, 0) }} newer="Newer" older="Older" />}
    </>
  )
}
