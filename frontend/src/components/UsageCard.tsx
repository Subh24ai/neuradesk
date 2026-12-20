import { useEffect, useState } from 'react'
import { api } from '../lib/api'
import { Section } from './ui'

interface Usage {
  tokens_today: number
  requests_today: number
  tokens_this_month: number
  daily_limit: number
  daily_request_limit: number
  /** Of whichever limit is closer; null without a limit. */
  percent_used: number | null
  limit_reached: boolean
  resets_at: string
}

const n = (v: number) => v.toLocaleString()

/** How much AI the organisation used today, and its daily allowance. */
export default function UsageCard({ token }: { token: string }) {
  const [usage, setUsage] = useState<Usage | null>(null)

  useEffect(() => {
    // Information only: without an answer the section is left out.
    api<Usage>('/admin/usage', token).then((r) => { if (r.ok) setUsage(r.data) })
  }, [token])

  if (!usage) return null
  const limited = usage.percent_used !== null
  const share = usage.percent_used ?? 0
  const of = (used: number, limit: number, what: string) => `${n(used)}${limit ? ` of ${n(limit)}` : ''} ${what}`
  const resets = new Date(usage.resets_at).toLocaleTimeString(undefined, { timeStyle: 'short' })

  return (
    <Section title="AI usage" description="How much your organisation used today.">
      <div className="panel p-5 sm:p-6">
        <p className="heading text-lg">{limited ? `${share}% of today’s allowance used` : `${n(usage.requests_today)} AI requests today`}</p>
        {limited && (
          <div className="mt-3 h-2.5 overflow-hidden rounded-full bg-mist-deep" role="progressbar" aria-label="Today’s AI usage"
            aria-valuenow={Math.min(share, 100)} aria-valuemin={0} aria-valuemax={100}>
            <div className={`h-full rounded-full ${usage.limit_reached ? 'bg-danger-600' : share >= 80 ? 'bg-brass-400' : 'bg-brand-600'}`} style={{ width: `${Math.min(share, 100)}%` }} />
          </div>
        )}
        <p className="mt-3 text-sm text-ink-mute">
          Today: {of(usage.tokens_today, usage.daily_limit, 'tokens')} and {of(usage.requests_today, usage.daily_request_limit, 'AI requests')}.
          {' '}This month: {n(usage.tokens_this_month)} tokens.{' '}
          {usage.limit_reached
            ? `New tickets go straight to your team until ${resets}.`
            : limited ? `If it runs out, tickets go to your team until ${resets}.` : 'There is no daily limit.'}
        </p>
      </div>
    </Section>
  )
}
