import { useCallback, useEffect, useRef, useState } from 'react'
import type { Notify } from '../App'
import { api } from '../lib/api'
import { PERSON_REFRESH_MS, useRefresh } from '../lib/refresh'
import { categoryLabel, decideTicket, statusMeta, teamLabel, type Decision, type TicketSummary } from '../lib/tickets'
import Feedback from './Feedback'
import Outcome from './Outcome'
import SupportMessages from './SupportMessages'
import { Button, Empty, Icon, Journey, PageHeader, buttonClass, type Stop } from './ui'

interface Props {
  ticketId: string
  token: string
  /** What was just sent. Missing when the page is opened again later. */
  sentText?: string
  onNew: (text: string) => void
  onToast: Notify
}

interface Message { node?: string; status?: string; output?: Record<string, string>; error?: string; trace_url?: string }

const MAX_RETRIES = 3
const POLL_MS = 4000

const TITLE: Record<string, string> = {
  resolved: 'Done', awaiting_confirmation: 'This needs your OK', escalated: 'A person is taking over',
  failed: 'This didn’t go through', cancelled: 'Request cancelled',
  awaiting_details: 'We need one more detail', awaiting_approval: 'Waiting for approval', rejected: 'Not approved',
}

/** The stops of a request, from what each agent reported and how it ended. */
function stopsFor(seen: Record<string, Record<string, string>>, ticket: TicketSummary | null): Stop[] {
  const ended = ticket !== null && !statusMeta(ticket.status).inProgress
  // After an answer or an approval it goes on: every step was seen, and the last one runs again.
  const next = ['intake_node', 'knowledge_node', 'action_node'].findIndex((n) => !seen[n])
  const at = ended ? 3 : next === -1 ? 2 : next
  const state = (i: number): Stop['state'] => (i < at ? 'done' : i === at ? 'active' : 'todo')
  const kind = categoryLabel(ticket?.category ?? seen.intake_node?.category)
  const last: Record<string, Pick<Stop, 'title' | 'note' | 'state'>> = {
    resolved: { title: seen.action_node?.action_taken === 'knowledge_answer' ? 'Answer found' : 'Done', state: 'done' },
    awaiting_confirmation: { title: 'Waiting for your OK', note: 'Nothing has been changed yet', state: 'you' },
    escalated: { title: 'Passed to a person', note: ticket?.assignee_group ? teamLabel(ticket.assignee_group) : 'The support team', state: 'person' },
    awaiting_details: { title: 'Waiting for your answer', note: 'Nothing has been changed yet', state: 'you' },
    awaiting_approval: { title: 'Waiting for approval', note: ticket?.approval ? `From ${ticket.approval.who}` : undefined, state: 'person' },
    rejected: { title: 'Not approved', note: 'Nothing was changed', state: 'failed' },
    failed: { title: 'Stopped', note: 'It was not finished', state: 'failed' },
    cancelled: { title: 'Cancelled', note: 'Nothing was changed', state: 'done' },
  }
  return [
    { key: 'read', title: state(0) === 'done' ? 'Request read' : 'Reading your request', note: state(0) === 'done' ? kind : 'Working out what you need', state: state(0) },
    { key: 'check', title: state(1) === 'done' ? 'Documents checked' : 'Checking your organisation’s documents', state: state(1) },
    ended
      ? { key: 'act', ...(last[ticket.status] ?? last.resolved) }
      : { key: 'act', title: 'Taking care of it', note: 'Answering, making the change, or finding the right person', state: state(2) },
  ]
}

/** A request being handled, live. Works after a reload too: the server has the state. */
export default function AgentTimeline({ ticketId, token, sentText, onNew, onToast }: Props) {
  const [seen, setSeen] = useState<Record<string, Record<string, string>>>({})
  const [ticket, setTicket] = useState<TicketSummary | null>(null)
  const [missing, setMissing] = useState(false)
  const [link, setLink] = useState<'live' | 'retrying' | 'polling'>('live')
  const [seconds, setSeconds] = useState(0)
  const [deciding, setDeciding] = useState<Decision | null>(null)
  const [decideError, setDecideError] = useState<string | null>(null)
  const started = useRef(Date.now())
  const team = useRef<string | null>(null)
  // A renewed token must not restart the connection.
  const tokenRef = useRef(token)
  tokenRef.current = token

  const ended = ticket !== null && !statusMeta(ticket.status).inProgress

  const show = useCallback((t: TicketSummary) => setTicket({ ...t, assignee_group: t.assignee_group ?? team.current }), [])

  useEffect(() => {
    let stopped = false
    let over = false
    let tries = 0
    let ws: WebSocket | undefined
    let timer: ReturnType<typeof setTimeout> | undefined

    /** Ask the server how the ticket stands: the one answer that is always right. */
    async function settle(): Promise<boolean> {
      const r = await api<TicketSummary>(`/tickets/${ticketId}`, tokenRef.current)
      if (stopped) return true
      if (!r.ok) {
        if (r.status === 404) { over = true; setMissing(true) }
        return over
      }
      show(r.data)
      over = !statusMeta(r.data.status).inProgress
      return over
    }

    async function poll() {
      if (stopped || await settle() || stopped) return
      setLink('polling')
      timer = setTimeout(poll, POLL_MS)
    }

    function connect() {
      if (stopped) return
      ws = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/ws/${ticketId}`)
      let closing = false
      const finish = () => { closing = true; ws?.close(); poll() }
      ws.onopen = () => { setLink('live'); ws?.send(JSON.stringify({ token: tokenRef.current })) }
      ws.onmessage = (ev: MessageEvent<string>) => {
        if (stopped || closing) return
        const msg = JSON.parse(ev.data) as Message
        if (msg.error || msg.status === 'error' || (msg.node === 'graph' && msg.status === 'complete')) { finish(); return }
        if (msg.output?.assignee_group) team.current = msg.output.assignee_group
        if (msg.node) setSeen((p) => ({ ...p, [msg.node!]: msg.output ?? {} }))
      }
      ws.onclose = () => {
        if (stopped || closing || over) return
        if (tries >= MAX_RETRIES) { poll(); return }
        setLink('retrying')
        timer = setTimeout(async () => { if (!(await settle())) connect() }, 1000 * 2 ** tries++)
      }
    }

    // Opened again later: show what is known at once, and only watch if it isn't over.
    if (sentText) timer = setTimeout(connect, 0)
    else settle().then((done) => { if (!done) connect() })
    return () => { stopped = true; clearTimeout(timer); ws?.close() }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ticketId])

  useEffect(() => {
    if (ended || !sentText) return
    const id = setInterval(() => setSeconds(Math.round((Date.now() - started.current) / 1000)), 500)
    return () => clearInterval(id)
  }, [ended, sentText])

  // Waiting for someone: their answer appears here without a reload. So does the end of a
  // request that was approved meanwhile and is now being carried out.
  const withPerson = ticket?.status === 'escalated'
  const waits = ticket !== null && statusMeta(ticket.status).waitsForPerson
  useRefresh(() => {
    api<TicketSummary>(`/tickets/${ticketId}`, tokenRef.current).then((r) => { if (r.ok && r.data.ticket_id === ticketId) show(r.data) })
  }, waits ? PERSON_REFRESH_MS : ticket && !ended ? POLL_MS : null)

  async function decide(d: Decision) {
    setDeciding(d)
    setDecideError(null)
    const r = await decideTicket(ticketId, token, d)
    setDeciding(null)
    if (!r.ok) { setDecideError(r.error); return }
    show(r.data)
    onToast(d === 'cancel' ? 'Request cancelled. Nothing was changed.' : r.data.status === 'resolved' ? 'Done.' : 'Thanks. Your OK was recorded.', 'success')
  }

  if (missing) return (
    <Empty icon="search" title="We can’t find this request" action={<a href="#/tickets" className={buttonClass()}>Open my tickets</a>}>
      The address may be wrong, or the request belongs to someone else.
    </Empty>
  )

  const text = sentText ?? ticket?.raw_text
  return (
    <div className="mx-auto max-w-[760px]">
      <PageHeader title={ended ? (TITLE[ticket.status] ?? 'Done') : 'We’re on it'}>
        {ended
          ? ticket.status === 'resolved' && !ticket.approval && seconds > 0 && `Finished in ${seconds} ${seconds === 1 ? 'second' : 'seconds'}.`
          : 'This usually takes a few seconds. You can leave this page; the result will be in My tickets.'}
      </PageHeader>

      <div className="panel overflow-hidden shadow-lift">
        <div className="border-b border-line bg-mist/60 px-5 py-4 sm:px-7">
          <p className="text-sm text-ink-mute">You asked</p>
          <p className="mt-0.5 line-clamp-4 whitespace-pre-line break-words text-[17px] font-medium leading-snug">{text ?? '…'}</p>
        </div>
        <div className="px-5 py-7 sm:px-7">
          <Journey stops={stopsFor(seen, ticket)} />
          {!ended && (link !== 'live' || seconds > 12) && (
            <p role="status" className="mt-6 flex items-center gap-2 text-sm text-ink-mute">
              <Icon name="clock" className="h-4 w-4" />
              {link === 'live' ? 'Taking a little longer than usual. It’s still being worked on.' : 'The live connection dropped. We’re still checking for the result.'}
            </p>
          )}
        </div>
        {ended && (
          <div aria-live="polite" className="reveal border-t border-line px-5 py-6 text-[17px] leading-relaxed sm:px-7">
            <Outcome ticket={ticket} token={token} deciding={deciding} error={decideError} onDecide={decide} onRetry={onNew} onChanged={show} />
            <Feedback ticket={ticket} token={token} onChanged={show} />
            {ticket.status !== 'awaiting_details' && <SupportMessages ticketId={ticketId} token={token} waiting={withPerson} />}
            {ticket.trace_url && (
              <a href={ticket.trace_url} target="_blank" rel="noreferrer" className="link mt-4 inline-flex items-center gap-1.5 text-sm">
                See how the agents worked <Icon name="external" className="h-3.5 w-3.5" weight={2} />
              </a>
            )}
          </div>
        )}
      </div>

      {ended && (
        <div className="mt-6 flex flex-wrap gap-2">
          <Button variant="secondary" icon="plus" onClick={() => onNew('')}>New request</Button>
          <a href="#/tickets" className={buttonClass('quiet')}>My tickets</a>
        </div>
      )}
    </div>
  )
}
