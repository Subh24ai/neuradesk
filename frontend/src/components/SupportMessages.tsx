import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { api } from '../lib/api'
import { PERSON_REFRESH_MS, useRefresh } from '../lib/refresh'
import { relativeTime } from '../lib/time'
import { Button } from './ui'

interface Message { id: string; content: string; is_admin_note: boolean; kind: string; created_at: string }

/**
 * The messages between the employee and the support team. While `waiting` for the team,
 * new ones appear by themselves and the employee can write.
 */
export default function SupportMessages({ ticketId, token, waiting }: { ticketId: string; token: string; waiting: boolean }) {
  const [messages, setMessages] = useState<Message[]>([])
  const [text, setText] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(async () => {
    const r = await api<{ comments: Message[] }>(`/tickets/${ticketId}/comments`, token)
    if (r.ok) setMessages(r.data.comments)
  }, [ticketId, token])
  useEffect(() => { load() }, [load, waiting])
  useRefresh(load, waiting ? PERSON_REFRESH_MS : null)

  async function send(e: FormEvent) {
    e.preventDefault()
    if (!text.trim() || sending) return
    setSending(true)
    setError(null)
    const r = await api<Message>(`/tickets/${ticketId}/comments`, token, { method: 'POST', json: { content: text.trim() }, fallback: 'Your message could not be sent.' })
    setSending(false)
    if (!r.ok) { setError(r.error); return }
    setMessages((p) => [...p, r.data])
    setText('')
  }

  if (messages.length === 0 && !waiting) return null
  return (
    <section className="mt-5 border-t border-line pt-4 text-base">
      <h3 className="text-sm font-semibold">Messages</h3>
      <ul aria-live="polite" className="mt-2 space-y-2 empty:hidden">
        {messages.map((m) => (
          <li key={m.id} className={`rounded-lg px-4 py-3 ${m.is_admin_note ? 'bg-person-50' : 'bg-mist'}`}>
            <p className="text-sm text-ink-mute"><span className="font-semibold text-ink-soft">{m.kind === 'question' ? 'NeuraDesk' : m.is_admin_note ? 'Support' : 'You'}</span>, {relativeTime(m.created_at)}</p>
            <p className="mt-0.5 whitespace-pre-line break-words">{m.content}</p>
          </li>
        ))}
      </ul>
      {waiting && (
        <form className="mt-3" onSubmit={send}>
          <div className="flex gap-2">
            <input type="text" value={text} maxLength={2000} onChange={(e) => setText(e.target.value)} aria-label="Message to the support team" placeholder="Add something that helps the support team" className="field min-w-0 flex-1" />
            <Button type="submit" variant="secondary" busy={sending} disabled={!text.trim()}>Send</Button>
          </div>
          {error && <p role="alert" className="mt-2 text-sm font-medium text-danger-700">{error}</p>}
        </form>
      )}
    </section>
  )
}
