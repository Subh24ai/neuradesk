import { useState, type FormEvent } from 'react'
import { api } from '../lib/api'
import type { TicketSummary } from '../lib/tickets'
import { Button } from './ui'

/** "Did this solve it?" under an answer. A no leads straight to a person. */
export default function Feedback({ ticket: t, token, onChanged }: {
  ticket: TicketSummary; token: string; onChanged: (t: TicketSummary) => void
}) {
  const [busy, setBusy] = useState<'yes' | 'no' | 'reopen' | null>(null)
  const [writing, setWriting] = useState(false)
  const [text, setText] = useState('')
  const [error, setError] = useState<string | null>(null)
  const answered = t.status === 'resolved'
  if (!answered && !(t.status === 'failed' && t.can_reopen)) return null

  async function rate(helpful: boolean) {
    setBusy(helpful ? 'yes' : 'no')
    setError(null)
    const r = await api<TicketSummary>(`/tickets/${t.ticket_id}/feedback`, token, { method: 'PUT', json: { helpful }, fallback: 'Your answer could not be saved.' })
    setBusy(null)
    if (!r.ok) { setError(r.error); return }
    setWriting(!helpful && Boolean(r.data.can_reopen))
    onChanged(r.data)
  }

  async function reopen(e: FormEvent) {
    e.preventDefault()
    if (!text.trim()) return
    setBusy('reopen')
    setError(null)
    const r = await api<TicketSummary>(`/tickets/${t.ticket_id}/reopen`, token, { method: 'POST', json: { content: text.trim() }, fallback: 'The ticket could not be reopened.' })
    setBusy(null)
    if (!r.ok) { setError(r.error); return }
    onChanged(r.data)
  }

  return (
    <section aria-label="Did this solve it?" className="mt-5 border-t border-line pt-4 text-base">
      {answered && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <h3 className="text-sm font-semibold">Did this solve it?</h3>
          <div className="flex gap-2">
            <Button variant="secondary" small aria-pressed={t.helpful === true} icon={t.helpful === true ? 'check' : undefined} busy={busy === 'yes'} disabled={busy !== null} onClick={() => rate(true)}>Yes</Button>
            <Button variant="secondary" small aria-pressed={t.helpful === false} icon={t.helpful === false ? 'check' : undefined} busy={busy === 'no'} disabled={busy !== null} onClick={() => rate(false)}>No</Button>
          </div>
          {t.helpful != null && !writing && <p role="status" className="text-sm text-ink-mute">Thanks for telling us.</p>}
        </div>
      )}
      {t.can_reopen && !writing && (t.helpful === false || !answered) && (
        <Button variant="secondary" small className={answered ? 'mt-3' : ''} onClick={() => setWriting(true)}>Ask a person to look at it</Button>
      )}
      {writing && (
        <form onSubmit={reopen} className="reveal mt-3">
          <label htmlFor={`reopen-${t.ticket_id}`} className="mb-1.5 block text-sm font-semibold">What is still wrong?</label>
          <textarea id={`reopen-${t.ticket_id}`} rows={3} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} className="field resize-y" />
          <p className="mt-1.5 text-sm text-ink-mute">This reopens the ticket, and a member of the support team will look at it.</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button type="submit" busy={busy === 'reopen'} disabled={busy !== null || !text.trim()}>Reopen ticket</Button>
            <Button variant="quiet" onClick={() => setWriting(false)}>Not now</Button>
          </div>
        </form>
      )}
      {error && <p role="alert" className="mt-3 text-sm font-medium text-danger-700">{error}</p>}
    </section>
  )
}
