import { relativeTime } from '../../lib/time'
import { Icon } from '../ui'
import type { TicketRow } from './types'

/** When a ticket should be answered, and who looks after it. */
export default function Due({ ticket: t }: { ticket: TicketRow }) {
  return (
    <>
      {t.overdue && <span className="inline-flex items-center gap-1.5 whitespace-nowrap font-semibold text-danger-700"><Icon name="warning" className="h-4 w-4" weight={2} />Overdue</span>}
      {!t.overdue && t.due_at && <span className="whitespace-nowrap">Answer due {relativeTime(t.due_at)}</span>}
      {t.status === 'escalated' && t.assigned_to_name && <span>With {t.assigned_to_name}</span>}
    </>
  )
}
