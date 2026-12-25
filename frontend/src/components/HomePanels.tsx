import { useCallback, useEffect, useState } from 'react'
import { api } from '../lib/api'
import { categoryLabel, statusMeta, type Actions, type TicketSummary } from '../lib/tickets'
import { relativeTime } from '../lib/time'
import { Notice, Status, buttonClass } from './ui'

const REFRESH_MS = 5000

interface TicketList { tickets: TicketSummary[]; total: number }

/** Shown while a request waits for this person's OK or answer. */
export function NeedsActionBanner({ token }: { token: string }) {
  const [count, setCount] = useState(0)
  useEffect(() => {
    let stopped = false
    api<TicketList>('/tickets/?status=awaiting_confirmation,awaiting_details&limit=1', token).then((r) => { if (!stopped && r.ok) setCount(r.data.total) })
    return () => { stopped = true }
  }, [token])
  if (count === 0) return null
  return (
    <div className="mb-8">
      <Notice tone="you" action={<a href="#/tickets/status/action" className={buttonClass('secondary', true)}>Review</a>}>
        <strong className="font-semibold">{count === 1 ? 'One request waits' : `${count} requests wait`} for you.</strong> Nothing has been changed yet.
      </Notice>
    </div>
  )
}

/** The five latest tickets; refreshes by itself while any is being worked on. */
export function RecentTickets({ token }: { token: string }) {
  const [tickets, setTickets] = useState<TicketSummary[] | null>(null)
  const [error, setError] = useState(false)

  const load = useCallback(async () => {
    const r = await api<TicketList>('/tickets/?limit=5', token)
    setError(!r.ok)
    if (r.ok) setTickets(r.data.tickets)
  }, [token])
  useEffect(() => { load() }, [load])

  const working = (tickets ?? []).some((t) => statusMeta(t.status).inProgress)
  useEffect(() => {
    if (!working) return
    const id = setInterval(load, REFRESH_MS)
    return () => clearInterval(id)
  }, [working, load])

  return (
    <section aria-labelledby="recent-h">
      <div className="flex items-baseline justify-between gap-3 border-b border-line pb-2">
        <h2 id="recent-h" className="heading text-[17px]">Recent tickets</h2>
        {tickets && tickets.length > 0 && <a href="#/tickets" className="link text-sm">See all</a>}
      </div>
      {tickets === null ? (
        error
          ? <p className="py-4 text-sm text-ink-mute">Your tickets didn’t load. <button type="button" onClick={load} className="link">Try again</button></p>
          : <div className="animate-pulse space-y-3 py-4" role="status" aria-label="Loading">{[0, 1, 2].map((i) => <div key={i} className="h-10 rounded-lg bg-mist-deep" />)}</div>
      ) : tickets.length === 0 ? (
        <p className="py-4 text-sm text-ink-mute">None yet. Your first request will show up here.</p>
      ) : (
        <ul className="divide-y divide-line">
          {tickets.map((t) => (
            <li key={t.ticket_id}>
              <a href={`#/tickets/${t.ticket_id}`} className="-mx-2 block rounded-lg px-2 py-3 transition-colors hover:bg-mist-deep">
                <span className="block truncate font-medium">{t.raw_text ?? categoryLabel(t.category) ?? 'Request'}</span>
                <span className="mt-0.5 flex items-center justify-between gap-3">
                  <Status status={t.status} />
                  <span className="whitespace-nowrap text-sm text-ink-mute">{relativeTime(t.created_at)}</span>
                </span>
              </a>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

const AUTOMATIC = [
  ['Done straight away', 'Password resets, outage reports, and questions your organisation’s documents answer.'],
  ['After approval', 'Leave and access, once your manager, HR or an admin says yes. Your organisation may let some through.'],
  ['Only with your OK', 'Removing access, or locking or deleting an account.'],
  ['Passed to a person', 'Anything we’re unsure about, with everything we found.'],
]

const BY_A_PERSON = [
  ['Answered straight away', 'Questions your organisation’s documents answer.'],
  ['Passed to a person', 'Password resets, account changes, approved leave and access, and anything we’re unsure about, with everything we found.'],
]

/** What to expect after sending. */
export function WhatHappens({ actions }: { actions: Actions | null }) {
  if (!actions) return null
  const what = actions === 'none' ? BY_A_PERSON : AUTOMATIC
  return (
    <section aria-labelledby="what-h">
      <h2 id="what-h" className="heading border-b border-line pb-2 text-[17px]">What happens next</h2>
      <dl className="space-y-4 pt-4">
        {what.map(([title, body]) => (
          <div key={title}>
            <dt className="font-semibold">{title}</dt>
            <dd className="text-sm text-ink-mute">{body}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}
