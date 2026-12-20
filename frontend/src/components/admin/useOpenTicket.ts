import { useState } from 'react'
import type { TicketRow } from './types'

/**
 * The one ticket that is open in a list. It stays in the list while it is open, even when
 * it no longer belongs there (a colleague closed it, say): otherwise the next live update
 * would take it away together with a half-written reply.
 */
export function useOpenTicket(tickets: TicketRow[]) {
  const [open, setOpen] = useState<TicketRow | null>(null)
  const gone = open !== null && !tickets.some((t) => t.ticket_id === open.ticket_id)
  return {
    rows: gone ? [open, ...tickets] : tickets,
    openId: open?.ticket_id ?? null,
    toggle: (t: TicketRow) => setOpen((o) => (o?.ticket_id === t.ticket_id ? null : t)),
    close: () => setOpen(null),
  }
}
