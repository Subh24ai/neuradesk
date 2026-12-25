import { useCallback, useEffect, useState, type FormEvent } from 'react'
import type { Notify } from '../App'
import { api } from '../lib/api'
import { PERSON_REFRESH_MS, useRefresh } from '../lib/refresh'
import { relativeTime } from '../lib/time'
import { Button, Empty, Loading, Notice, PageHeader } from './ui'

interface Item {
  id: string
  requester_name: string
  requester_email: string
  summary: string
  request_text: string
  status: 'pending' | 'approved' | 'rejected' | 'expired'
  sent_to: string
  decided_by_name: string | null
  decided_at: string | null
  comment: string | null
  expires_at: string
  created_at: string
}

export interface ApprovalList { is_approver: boolean; waiting: Item[]; decided: Item[] }

function Waiting({ a, token, onDecided, onToast }: { a: Item; token: string; onDecided: () => void; onToast: Notify }) {
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState<'yes' | 'no' | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function decide(approve: boolean) {
    setBusy(approve ? 'yes' : 'no')
    setError(null)
    const r = await api(`/approvals/${a.id}/decision`, token, { method: 'POST', json: { approve, comment: approve ? null : reason.trim() }, fallback: 'Your decision could not be saved.' })
    setBusy(null)
    if (!r.ok) {
      setError(r.error)
      if (r.status === 409) { onToast(r.error, 'error'); onDecided() }
      return
    }
    onToast(approve ? `Approved. ${a.requester_name} will see the result on the ticket.` : `Rejected. ${a.requester_name} can read your reason.`, 'success')
    onDecided()
  }

  return (
    <li className="px-5 py-5 sm:px-6">
      <p className="text-[17px] font-semibold leading-snug">{a.summary}</p>
      <p className="mt-1 flex flex-wrap gap-x-4 gap-y-0.5 text-sm text-ink-mute">
        <span>{a.requester_name}{a.requester_name !== a.requester_email && ` (${a.requester_email})`}</span>
        <span>Asked {relativeTime(a.created_at)}</span>
        <span>Sent to {a.sent_to === 'Any admin' ? 'any admin' : a.sent_to}</span>
        <span>Passed on {relativeTime(a.expires_at)}</span>
      </p>
      <blockquote className="mt-3 max-w-[68ch] whitespace-pre-line break-words border-l-2 border-line pl-4 text-ink-soft">{a.request_text}</blockquote>
      {!rejecting ? (
        <div className="mt-4 flex flex-wrap gap-2">
          <Button icon="check" busy={busy === 'yes'} disabled={busy !== null} onClick={() => decide(true)}>Approve</Button>
          <Button variant="secondary" disabled={busy !== null} onClick={() => setRejecting(true)}>Reject</Button>
        </div>
      ) : (
        <form className="reveal mt-4 max-w-[68ch]" onSubmit={(e: FormEvent) => { e.preventDefault(); if (reason.trim()) decide(false) }}>
          <label htmlFor={`reason-${a.id}`} className="mb-1.5 block text-sm font-semibold">Why not? {a.requester_name} will read this.</label>
          <textarea id={`reason-${a.id}`} rows={2} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} className="field resize-y" />
          <div className="mt-3 flex flex-wrap gap-2">
            <Button type="submit" variant="danger" busy={busy === 'no'} disabled={busy !== null || !reason.trim()}>Reject request</Button>
            <Button variant="quiet" disabled={busy !== null} onClick={() => setRejecting(false)}>Back</Button>
          </div>
        </form>
      )}
      {error && <p role="alert" className="mt-3 text-sm font-medium text-danger-700">{error}</p>}
    </li>
  )
}

const RESULT = { approved: 'Approved', rejected: 'Rejected', expired: 'Not decided in time', pending: 'Waiting' }

/** Leave and access requests that wait for this person's yes or no. */
export default function Approvals({ token, onToast, onCount }: { token: string; onToast: Notify; onCount: (n: number) => void }) {
  const [list, setList] = useState<ApprovalList | null>(null)
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(async () => {
    const r = await api<ApprovalList>('/approvals', token, { fallback: 'The requests could not be loaded.' })
    if (!r.ok) { setError(r.error); return }
    setError(null)
    setList(r.data)
    onCount(r.data.waiting.length)
  }, [token, onCount])
  useEffect(() => { load() }, [load])
  useRefresh(load, PERSON_REFRESH_MS)

  return (
    <>
      <PageHeader title="Approvals">Leave and access requests that wait for your yes or no. Nothing happens before that.</PageHeader>
      {error && <div className="mb-5"><Notice tone="error" action={<Button variant="secondary" small onClick={load}>Try again</Button>}>{error}</Notice></div>}
      {!list ? !error && <Loading rows={2} /> : (
        <>
          {list.waiting.length === 0
            ? <Empty icon="check" title="Nothing is waiting for you">New requests appear here by themselves.</Empty>
            : <ul className="panel divide-y divide-line overflow-hidden" aria-label="Waiting for a decision">{list.waiting.map((a) => <Waiting key={a.id} a={a} token={token} onDecided={load} onToast={onToast} />)}</ul>}
          {list.decided.length > 0 && (
            <section aria-labelledby="decided-h" className="mt-12">
              <h2 id="decided-h" className="heading text-xl">Decided lately</h2>
              <ul className="panel mt-4 divide-y divide-line overflow-hidden">
                {list.decided.map((a) => (
                  <li key={a.id} className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 px-5 py-4 sm:px-6">
                    <div className="min-w-0 flex-1 basis-64">
                      <p className="font-semibold">{a.summary}</p>
                      <p className="break-words text-sm text-ink-mute">{a.requester_name}{a.comment && `. Reason: ${a.comment}`}</p>
                    </div>
                    <p className="text-sm text-ink-soft"><span className="font-semibold">{RESULT[a.status]}</span>{a.decided_by_name && ` by ${a.decided_by_name}`}{a.decided_at && `, ${relativeTime(a.decided_at)}`}</p>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </>
  )
}
