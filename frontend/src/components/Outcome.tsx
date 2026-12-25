import { statusMeta, teamLabel, type Decision, type TicketSummary } from '../lib/tickets'
import { relativeTime } from '../lib/time'
import { Button, CopyButton } from './ui'

/** How a request ended, or what it waits for. Used on the live page and in My tickets. */
export default function Outcome({ ticket: t, deciding, error, onDecide, onRetry }: {
  ticket: TicketSummary
  deciding: Decision | null
  error?: string | null
  onDecide: (d: Decision) => void
  onRetry: (text: string) => void
}) {
  const meta = statusMeta(t.status)
  if (meta.inProgress) return <p>We’re working on this. The page updates by itself, and you don’t need to stay here.</p>
  if (meta.needsAction) {
    return (
      <div className="rounded-xl border border-brass-200 bg-brass-50 p-5">
        <p className="font-semibold">{t.escalation_reason ?? 'This changes your account, so it needs your OK first.'}</p>
        <p className="mt-1 text-sm text-ink-soft">Nothing has been changed yet.</p>
        {error && <p role="alert" className="mt-3 text-sm font-medium text-danger-700">{error}</p>}
        <div className="mt-4 flex flex-wrap gap-2">
          <Button variant="danger" busy={deciding === 'confirm-action'} disabled={deciding !== null} onClick={() => onDecide('confirm-action')}>Go ahead</Button>
          <Button variant="secondary" busy={deciding === 'cancel'} disabled={deciding !== null} onClick={() => onDecide('cancel')}>Cancel request</Button>
        </div>
      </div>
    )
  }
  if (t.status === 'awaiting_approval') {
    return (
      <div className="rounded-xl bg-person-50 p-5">
        {t.approval && <p className="font-semibold">{t.approval.summary}</p>}
        <p className="mt-1">{t.escalation_reason ?? 'Someone has to approve this first. Nothing has been changed yet.'}</p>
        {t.approval && <p className="mt-1 text-sm text-ink-soft">If nobody answers, we pass it on {relativeTime(t.approval.expires_at)}.</p>}
        {error && <p role="alert" className="mt-3 text-sm font-medium text-danger-700">{error}</p>}
        <Button variant="secondary" small className="mt-4" busy={deciding === 'cancel'} disabled={deciding !== null} onClick={() => onDecide('cancel')}>Cancel request</Button>
      </div>
    )
  }
  if (t.status === 'failed') {
    return (
      <div>
        <p>{t.escalation_reason ?? 'Something went wrong on our side and this request was not finished.'}</p>
        {t.raw_text && <Button variant="secondary" small className="mt-4" onClick={() => onRetry(t.raw_text!)}>Send it again</Button>}
      </div>
    )
  }
  if (t.status === 'escalated') {
    return (
      <div>
        <p>{t.escalation_reason ?? 'This one needs a member of the support team.'}</p>
        <p className="mt-1.5 text-sm text-ink-mute">{t.assigned_to_name ? `${t.assigned_to_name} has it. ` : t.assignee_group ? `${teamLabel(t.assignee_group)} has it. ` : ''}Their reply will appear on this ticket.</p>
      </div>
    )
  }
  return (
    <div>
      <p className="whitespace-pre-line break-words">{t.resolution ?? (t.status === 'cancelled' ? 'You cancelled this request. Nothing was changed.' : 'Done.')}</p>
      {t.resolution && t.status === 'resolved' && <div className="mt-4"><CopyButton text={t.resolution} label="Copy reply" /></div>}
    </div>
  )
}
