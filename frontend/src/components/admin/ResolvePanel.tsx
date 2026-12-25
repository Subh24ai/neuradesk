import { useEffect, useState } from 'react'
import type { Notify } from '../../App'
import { api } from '../../lib/api'
import { categoryLabel, statusMeta } from '../../lib/tickets'
import { relativeTime } from '../../lib/time'
import { Button, Notice, buttonClass } from '../ui'
import { nameOf, type Member, type TicketRow } from './types'

interface Comment { id: string; content: string; is_admin_note: boolean; created_at: string }

const APPROVAL = { pending: 'Waiting for', approved: 'Approved by', rejected: 'Rejected by', expired: 'Not decided in time by', cancelled: 'Cancelled. It was with' }

/** Everything a support person needs for one ticket: what was found, reply, messages. */
export default function ResolvePanel({ ticket: t, admins, token, onDone, onChanged, onToast }: {
  ticket: TicketRow; admins: Member[]; token: string; onDone: () => void; onChanged: () => void; onToast: Notify
}) {
  const [reply, setReply] = useState(t.admin_note ?? '')
  const [saving, setSaving] = useState<string | null>(null)
  // What this admin was looking at when they began. If a colleague closes the ticket
  // meanwhile, the server says so instead of replacing their answer.
  const [seen, setSeen] = useState<string | undefined>(t.status)
  const [error, setError] = useState<string | null>(null)
  const [comments, setComments] = useState<Comment[]>([])
  const [message, setMessage] = useState('')
  const [posting, setPosting] = useState(false)
  const [assignee, setAssignee] = useState(t.assigned_to ?? '')
  const [assigning, setAssigning] = useState(false)
  const path = `/admin/tickets/${t.ticket_id}`
  const confirmed = !statusMeta(t.status).inProgress

  useEffect(() => {
    let stopped = false
    api<{ comments: Comment[] }>(`${path}/comments`, token).then((r) => { if (!stopped && r.ok) setComments(r.data.comments) })
    return () => { stopped = true }
  }, [path, token])

  async function update(status: 'resolved' | 'escalated') {
    setSaving(status)
    setError(null)
    const r = await api(path, token, { method: 'PATCH', json: { status, admin_note: reply.trim() || undefined, expected_status: seen }, fallback: 'The ticket could not be updated.' })
    setSaving(null)
    if (!r.ok) {
      setError(r.code === 'TICKET_CHANGED' ? `${r.error} To replace it with yours, send again.` : r.error)
      if (r.code === 'TICKET_CHANGED') setSeen(undefined)
      return
    }
    onToast(status === 'resolved' ? 'Resolved. The employee can see your reply.' : 'Moved to your team.', 'success')
    onDone()
  }

  async function assign(id: string) {
    const before = assignee
    setAssignee(id)
    setAssigning(true)
    const r = await api(`${path}/assignee`, token, { method: 'PUT', json: { user_id: id || null }, fallback: 'The ticket could not be assigned.' })
    setAssigning(false)
    if (!r.ok) { setAssignee(before); onToast(r.error, 'error'); return }
    const person = admins.find((a) => a.id === id)
    onToast(person ? `Assigned to ${nameOf(person)}.` : 'Assigned to nobody.', 'success')
    onChanged()
  }

  async function post() {
    if (!message.trim() || posting) return
    setPosting(true)
    const r = await api<Comment>(`${path}/comments`, token, { method: 'POST', json: { content: message.trim() }, fallback: 'The message could not be sent.' })
    setPosting(false)
    if (!r.ok) { onToast(r.error, 'error'); return }
    setComments((p) => [...p, r.data])
    setMessage('')
    onChanged()
  }

  return (
    <div className="reveal grid gap-x-10 gap-y-6 px-5 pb-6 pt-3 sm:px-6 lg:grid-cols-[minmax(0,1fr)_280px]">
      <div className="min-w-0 space-y-6">
        {t.status === 'awaiting_approval' ? (
          <Notice tone="you" action={<a href="#/approvals" className={buttonClass('secondary', true)}>Open approvals</a>}>
            This request waits for approval. Nothing happens until someone decides.
          </Notice>
        ) : <div>
          <label htmlFor={`reply-${t.ticket_id}`} className="mb-1.5 block text-sm font-semibold">Reply to employee</label>
          <textarea id={`reply-${t.ticket_id}`} rows={4} maxLength={2000} value={reply} onChange={(e) => setReply(e.target.value)}
            placeholder="Say what you did, or what they should do next." className="field resize-y" />
          {error && <div className="mt-3"><Notice tone="error">{error}</Notice></div>}
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Button icon="check" busy={saving === 'resolved'} disabled={saving !== null || !reply.trim()} onClick={() => update('resolved')}>Send reply and resolve</Button>
            {confirmed && t.status !== 'escalated' && (
              <Button variant="secondary" busy={saving === 'escalated'} disabled={saving !== null} onClick={() => update('escalated')}>Move to your team</Button>
            )}
          </div>
        </div>}

        <section aria-label="Messages" className="border-t border-line pt-5">
          <h3 className="text-sm font-semibold">Messages</h3>
          <p className="text-sm text-ink-mute">Ask or share something without closing the ticket. The employee can read these.</p>
          {comments.length > 0 && (
            <ul className="mt-3 space-y-2">
              {comments.map((c) => (
                <li key={c.id} className={`rounded-lg px-4 py-2.5 ${c.is_admin_note ? 'bg-person-50' : 'bg-brass-50'}`}>
                  <p className="text-sm text-ink-mute"><span className="font-semibold text-ink-soft">{c.is_admin_note ? 'Your team' : 'Employee'}</span>, {relativeTime(c.created_at)}</p>
                  <p className="mt-0.5 whitespace-pre-line break-words">{c.content}</p>
                </li>
              ))}
            </ul>
          )}
          <form className="mt-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); post() }}>
            <input type="text" value={message} maxLength={2000} onChange={(e) => setMessage(e.target.value)} aria-label="Message to the employee" placeholder="Write a message" className="field min-w-0 flex-1" />
            <Button type="submit" variant="secondary" busy={posting} disabled={!message.trim()}>Send</Button>
          </form>
        </section>
      </div>

      <dl className="space-y-4 text-sm lg:border-l lg:border-line lg:pl-6">
        <div>
          <dt className="mb-1.5 font-semibold"><label htmlFor={`assignee-${t.ticket_id}`}>Assigned to</label></dt>
          <dd>
            <select id={`assignee-${t.ticket_id}`} value={assignee} disabled={assigning} onChange={(e) => assign(e.target.value)} className="field">
              <option value="">Nobody</option>
              {assignee && !admins.some((a) => a.id === assignee) && <option value={assignee}>{t.assigned_to_name ?? 'Someone else'}</option>}
              {admins.map((a) => <option key={a.id} value={a.id}>{nameOf(a)}</option>)}
            </select>
          </dd>
        </div>
        {t.approval && (
          <div>
            <dt className="font-semibold">Approval</dt>
            <dd className="text-ink-soft">{t.approval.summary}. {APPROVAL[t.approval.status]} {t.approval.who}.{t.approval.comment && ` Reason: ${t.approval.comment}`}</dd>
          </div>
        )}
        {t.helpful !== null && <div><dt className="font-semibold">Did this solve it?</dt><dd className="text-ink-soft">The employee said {t.helpful ? 'yes' : 'no'}.</dd></div>}
        <div>
          <dt className="font-semibold">NeuraDesk thinks this is</dt>
          <dd className="text-ink-soft">{categoryLabel(t.category) ?? 'Not sorted'}{t.confidence != null && ` (${Math.round(t.confidence * 100)}% sure)`}</dd>
        </div>
        {t.escalation_reason && t.status !== 'awaiting_approval' && <div><dt className="font-semibold">Why it needs a person</dt><dd className="text-ink-soft">{t.escalation_reason}</dd></div>}
        {t.resolution && (
          <div>
            <dt className="font-semibold">{t.status === 'escalated' && t.helpful === false ? 'Earlier answer, which didn’t help' : t.status === 'escalated' ? 'Draft answer, not shown to the employee' : 'Current reply'}</dt>
            <dd className="whitespace-pre-line break-words text-ink-soft">{t.resolution}</dd>
          </div>
        )}
        <div><dt className="font-semibold">Reference</dt><dd className="text-ink-soft">{t.ticket_id.slice(0, 8).toUpperCase()}</dd></div>
      </dl>
    </div>
  )
}
