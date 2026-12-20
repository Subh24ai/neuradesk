import { useCallback, useEffect, useState } from 'react'
import { api } from '../lib/api'
import { PERSON_REFRESH_MS, useRefresh } from '../lib/refresh'
import { relativeTime } from '../lib/time'

interface SupportMessage { id: string; content: string; created_at: string }

/** What the support team wrote on this ticket. New messages appear by themselves while `waiting`. */
export default function SupportMessages({ ticketId, token, waiting }: { ticketId: string; token: string; waiting: boolean }) {
  const [messages, setMessages] = useState<SupportMessage[]>([])
  const load = useCallback(async () => {
    const r = await api<{ comments: SupportMessage[] }>(`/tickets/${ticketId}/comments`, token)
    if (r.ok) setMessages(r.data.comments)
  }, [ticketId, token])
  useEffect(() => { load() }, [load])
  useRefresh(load, waiting ? PERSON_REFRESH_MS : null)
  if (messages.length === 0) return null
  return (
    <section aria-live="polite" className="mt-5 border-t border-line pt-4">
      <h3 className="text-sm font-semibold">Messages from support</h3>
      <ul className="mt-2 space-y-2">
        {messages.map((m) => (
          <li key={m.id} className="rounded-lg bg-person-50 px-4 py-3">
            <p className="whitespace-pre-line break-words">{m.content}</p>
            <p className="mt-1 text-sm text-ink-mute">{relativeTime(m.created_at)}</p>
          </li>
        ))}
      </ul>
    </section>
  )
}
