import { useState } from 'react'
import type { Notify } from '../../App'
import { api } from '../../lib/api'
import { CATEGORY_LABEL, DESK_LABEL, PRIORITY_LABEL } from '../../lib/tickets'
import type { TicketRow } from './types'

/** Correct what NeuraDesk got wrong. Nothing is carried out by this. */
export default function Sorting({ ticket: t, token, desks, onChanged, onMoved, onToast }: {
  ticket: TicketRow; token: string; desks: string[]; onChanged: () => void
  /** The ticket went to a team whose tickets this person can't see. */
  onMoved: () => void; onToast: Notify
}) {
  const [now, setNow] = useState({ category: t.category ?? 'unknown', priority: t.priority ?? 'MEDIUM', desk: t.desk, sure: t.confidence })
  const [busy, setBusy] = useState(false)

  async function change(body: { category?: string; priority?: string; desk?: string }) {
    setBusy(true)
    const r = await api<TicketRow>(`/admin/tickets/${t.ticket_id}/sorting`, token, { method: 'PATCH', json: body, fallback: 'The ticket could not be changed.' })
    setBusy(false)
    if (!r.ok) { onToast(r.error, 'error'); return }
    setNow({ category: r.data.category ?? 'unknown', priority: r.data.priority ?? 'MEDIUM', desk: r.data.desk, sure: r.data.confidence })
    if (!desks.includes(r.data.desk)) { onToast(`Moved to the ${DESK_LABEL[r.data.desk]} team. You can no longer open it.`, 'success'); onMoved(); return }
    onToast('Changed.', 'success')
    onChanged()
  }

  const select = (name: 'category' | 'priority' | 'desk', label: string, options: Record<string, string>) => (
    <div>
      <dt className="mb-1.5 font-semibold"><label htmlFor={`${name}-${t.ticket_id}`}>{label}</label></dt>
      <dd>
        <select id={`${name}-${t.ticket_id}`} value={now[name]} disabled={busy} onChange={(e) => change({ [name]: e.target.value })} className="field">
          {Object.entries(options).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
        </select>
      </dd>
    </div>
  )
  return (
    <>
      {select('category', now.sure != null ? `Kind of request (NeuraDesk is ${Math.round(now.sure * 100)}% sure)` : 'Kind of request', CATEGORY_LABEL)}
      {select('priority', 'Priority', PRIORITY_LABEL)}
      {select('desk', 'Team', DESK_LABEL)}
    </>
  )
}
