import { useCallback, useEffect, useRef, useState } from 'react'
import type { Notify } from '../App'
import { api } from '../lib/api'
import AllTickets from './admin/AllTickets'
import KnowledgeBase from './admin/KnowledgeBase'
import { Figures, ReviewQueue, Setup, Solved, type SetupStep } from './admin/Overview'
import People from './admin/People'
import Questions from './admin/Questions'
import type { Invite, Member, Staff, Stats, TicketRow } from './admin/types'
import AuditLog from './AuditLog'
import OrgSettings from './OrgSettings'
import { Button, Icon, Loading, Notice, PageHeader, buttonClass, type IconName } from './ui'

export type AdminSection = 'overview' | 'tickets' | 'questions' | 'documents' | 'people' | 'activity' | 'settings'

export const ADMIN_SECTIONS: { key: AdminSection; label: string; icon: IconName; intro: string; staff?: boolean }[] = [
  { key: 'overview', label: 'Overview', icon: 'shield', intro: 'What needs your team, and how the helpdesk is doing.', staff: true },
  { key: 'tickets', label: 'All tickets', icon: 'inbox', intro: 'Every request your team handles.', staff: true },
  { key: 'questions', label: 'Unanswered questions', icon: 'info', intro: 'What people asked and your documents didn’t answer. Write it down once, and NeuraDesk knows it.', staff: true },
  { key: 'documents', label: 'Knowledge base', icon: 'book', intro: 'The documents NeuraDesk answers from.' },
  { key: 'people', label: 'People', icon: 'people', intro: 'Who can use the helpdesk, and what they can do.' },
  { key: 'activity', label: 'Activity', icon: 'clock', intro: 'Who did what, newest first.' },
  { key: 'settings', label: 'Settings', icon: 'settings', intro: 'Connect your systems, choose who is told, and set the rules for approvals and old data.' },
]

/** What a role may open: support staff answer tickets, admins also run the organisation. */
export const sectionsFor = (role: string) => ADMIN_SECTIONS.filter((s) => s.staff || role === 'admin')

const hiddenKey = (orgId: string) => `nd_setup_dismissed_${orgId}`

interface Props {
  token: string
  section: AdminSection
  role: string
  /** Which tickets to show on "All tickets". */
  filter?: string
  /** The signed-in admin, who can't change their own role or access. */
  currentUserId: string
  onToast: Notify
  /** Keeps the number in the main menu in step with this page. */
  onReviewCount: (n: number) => void
}

export default function AdminDashboard({ token, section, role, filter, currentUserId, onToast, onReviewCount }: Props) {
  const [stats, setStats] = useState<Stats | null>(null)
  const [queue, setQueue] = useState<TicketRow[] | null>(null)
  const isAdmin = role === 'admin'
  const [staff, setStaff] = useState<Staff[]>([])
  const [staffTeams, setStaffTeams] = useState<string[]>([])
  const [members, setMembers] = useState<Member[] | null>(null)
  const [invites, setInvites] = useState<Invite[]>([])
  const [kbCount, setKbCount] = useState<number | null>(null)
  const [orgId, setOrgId] = useState<string | null>(null)
  const [setupHidden, setSetupHidden] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [live, setLive] = useState<boolean | null>(null)
  const [version, setVersion] = useState(0)
  const strip = useRef<HTMLElement>(null)

  const loadTickets = useCallback(async () => {
    const [s, q, c] = await Promise.all([
      api<Stats>('/admin/stats', token),
      api<{ tickets: TicketRow[] }>('/admin/tickets?status=escalated&limit=100', token),
      api<{ staff: Staff[]; teams: string[] }>('/admin/staff', token),
    ])
    if (c.ok) { setStaff(c.data.staff); setStaffTeams(c.data.teams) }
    if (s.ok) { setStats(s.data); onReviewCount(s.data.escalated) }
    if (q.ok) setQueue(q.data.tickets)
    setError(!s.ok ? s.error : !q.ok ? q.error : null)
  }, [token, onReviewCount])

  const loadPeople = useCallback(async () => {
    if (!isAdmin) return
    const [m, i] = await Promise.all([api<{ members: Member[] }>('/orgs/members', token), api<{ invites: Invite[] }>('/admin/invites', token)])
    if (m.ok) setMembers(m.data.members)
    if (i.ok) setInvites(i.data.invites)
    if (!m.ok) setError(m.error)
  }, [token, isAdmin])

  const loadSetup = useCallback(async () => {
    if (!isAdmin) return
    const [o, k] = await Promise.all([api<{ id: string }>('/orgs/me', token), api<{ total: number }>('/admin/kb', token)])
    if (k.ok) setKbCount(k.data.total)
    if (!o.ok) return
    try { setSetupHidden(localStorage.getItem(hiddenKey(o.data.id)) === '1') } catch { /* storage unavailable */ }
    setOrgId(o.data.id)
  }, [token, isAdmin])

  const loadAll = useCallback(() => { setError(null); loadTickets(); loadPeople(); loadSetup() }, [loadTickets, loadPeople, loadSetup])
  useEffect(() => { loadSetup() }, [loadSetup])
  // Read again with every section: a new role under People changes which tickets are shown.
  useEffect(() => { loadTickets() }, [loadTickets, section])

  // People change without this page knowing (someone joins, or locks their account),
  // so the list is read again whenever it is opened or the tab is returned to.
  const onPeople = section === 'people'
  useEffect(() => {
    loadPeople()
    if (!onPeople) return
    window.addEventListener('focus', loadPeople)
    return () => window.removeEventListener('focus', loadPeople)
  }, [loadPeople, onPeople])

  const ticketsChanged = useCallback(() => { loadTickets(); setVersion((v) => v + 1) }, [loadTickets])

  // Live updates. EventSource can't send headers, so a token has to go in the address,
  // and addresses end up in server logs. The session token is therefore never used here:
  // every connection first swaps it for a 60-second token that only opens this stream.
  useEffect(() => {
    let stream: EventSource | null = null
    let stopped = false
    let retry: ReturnType<typeof setTimeout> | undefined
    const again = (ms: number) => { if (!stopped) { setLive(false); retry = setTimeout(open, ms) } }
    async function open() {
      const r = await api<{ token: string }>('/admin/stream-token', token, { method: 'POST' })
      if (stopped) return
      if (!r.ok) { again(5000); return }
      const es = new EventSource(`/admin/stream?token=${encodeURIComponent(r.data.token)}`)
      stream = es
      es.onopen = () => setLive(true)
      es.onmessage = (e: MessageEvent<string>) => {
        try {
          const ev = JSON.parse(e.data) as Partial<TicketRow> & { by_admin?: boolean; news?: string }
          if (ev.news) onToast(ev.news)
          else if (ev.status === 'escalated' && !ev.by_admin) onToast(`New ticket for your team${ev.user_email ? ` from ${ev.user_email}` : ''}`)
        } catch { /* not a ticket: refresh anyway */ }
        ticketsChanged()
      }
      // The browser would retry with the same, soon expired, address: reconnect ourselves.
      es.onerror = () => { es.close(); again(3000) }
    }
    open()
    return () => { stopped = true; clearTimeout(retry); stream?.close() }
  }, [token, ticketsChanged, onToast])

  // On a phone, keep the chosen section in view in the strip.
  useEffect(() => {
    const el = strip.current?.querySelector<HTMLElement>('[aria-current]')
    if (el && strip.current) strip.current.scrollLeft = el.offsetLeft - strip.current.offsetWidth / 2 + el.offsetWidth / 2
  }, [section])

  const here = ADMIN_SECTIONS.find((s) => s.key === section)!
  // The list of people is for admins; support staff get only the names of the teams.
  const knownTeams = members ? [...new Map(members.filter((m) => m.team).map((m) => [m.team!.toLowerCase(), m.team!])).values()].sort() : staffTeams
  const desks = stats?.desks ?? []
  const steps: SetupStep[] = [
    { label: 'Add your documents', hint: 'Answers come only from your own policies and guides.', done: (kbCount ?? 0) > 0, action: 'Add documents', href: '#/admin/documents' },
    { label: 'Invite your team', hint: 'Create an invite for each person who should join.', done: (members?.length ?? 0) > 1 || invites.length > 0, action: 'Invite people', href: '#/admin/people' },
    { label: 'Send a test request', hint: 'See how a request is handled from start to end.', done: (stats?.total ?? 0) > 0, action: 'Send a request', href: '#/' },
  ]
  const setupKnown = kbCount !== null && members !== null && stats !== null && orgId !== null
  const showSetup = setupKnown && !setupHidden && steps.some((s) => !s.done)

  return (
    <>
      <nav ref={strip} aria-label="Admin sections" className="scroll-x relative -mx-4 -mt-7 mb-7 flex gap-1 border-b border-line bg-white px-3 sm:-mx-8 sm:px-7 lg:hidden">
        {sectionsFor(role).map((s) => (
          <a key={s.key} href={`#/admin/${s.key}`} aria-current={s.key === section ? 'page' : undefined}
            className={`-mb-px flex min-h-[48px] items-center whitespace-nowrap border-b-2 px-2.5 text-[15px] font-semibold ${s.key === section ? 'border-brand-600 text-brand-700' : 'border-transparent text-ink-mute'}`}>
            {s.label}
          </a>
        ))}
      </nav>

      <PageHeader title={here.label}>
        {here.intro}
        {section === 'overview' && live === false && <span role="status" className="mt-1 flex items-center gap-1.5 text-sm text-ink-mute"><Icon name="refresh" className="h-4 w-4" />Live updates are paused. Reconnecting.</span>}
      </PageHeader>

      {error && section !== 'activity' && section !== 'settings' && section !== 'documents' && (
        <div className="mb-6"><Notice tone="error" action={<Button variant="secondary" small onClick={loadAll}>Try again</Button>}>{error}</Notice></div>
      )}

      {section === 'overview' && (
        <>
          {showSetup && (
            <Setup steps={steps} onHide={() => {
              setSetupHidden(true)
              try { localStorage.setItem(hiddenKey(orgId!), '1') } catch { /* storage unavailable */ }
            }} />
          )}
          {isAdmin && stats && !desks.includes('hr') && <div className="mb-6"><Notice tone="info">HR tickets are private to your HR support team, so they aren’t shown or counted here.</Notice></div>}
          {stats && stats.gaps > 0 && (
            <div className="mb-6">
              <Notice tone="info" action={<a href="#/admin/questions" className={buttonClass('secondary', true)}>See them</a>}>
                {stats.gaps === 1 ? 'One question had' : `${stats.gaps} questions had`} no good answer in your documents.
              </Notice>
            </div>
          )}
          {stats ? <Figures stats={stats} /> : !error && <div className="panel mb-10 h-[130px] animate-pulse" role="status" aria-label="Loading" />}
          {(queue || !error) && <ReviewQueue tickets={queue ?? []} staff={staff} desks={desks} knownTeams={knownTeams} total={stats?.escalated ?? 0} loading={!queue} token={token} onToast={onToast} onChanged={ticketsChanged} />}
          {stats && <Solved feedback={stats.feedback} />}
        </>
      )}
      {section === 'tickets' && <AllTickets token={token} stats={stats} staff={staff} knownTeams={knownTeams} filter={filter} version={version} onToast={onToast} onChanged={ticketsChanged} />}
      {section === 'questions' && <Questions token={token} knownTeams={knownTeams} version={version} onToast={onToast} onChanged={loadTickets} />}
      {section === 'documents' && <KnowledgeBase token={token} knownTeams={knownTeams} onToast={onToast} onCountChange={setKbCount} />}
      {section === 'people' && (members
        ? <People token={token} members={members} invites={invites} knownTeams={knownTeams} currentUserId={currentUserId} onInvitesChange={setInvites} onChanged={loadPeople} onToast={onToast} />
        : !error && <Loading />)}
      {section === 'activity' && <AuditLog token={token} />}
      {section === 'settings' && <OrgSettings token={token} onToast={onToast} />}
    </>
  )
}
