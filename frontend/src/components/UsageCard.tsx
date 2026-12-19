import { useEffect, useState } from 'react'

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
    fetch('/admin/usage', { headers: { Authorization: `Bearer ${token}` } })
      .then(async (r) => { if (r.ok) setUsage(await r.json()) })
      .catch(() => { /* the card is information only: leave it out */ })
  }, [token])

  if (!usage) return null
  const limited = usage.percent_used !== null
  const share = usage.percent_used ?? 0
  const of = (used: number, limit: number, what: string) => `${n(used)}${limit ? ` of ${n(limit)}` : ''} ${what}`
  const resets = new Date(usage.resets_at).toLocaleTimeString(undefined, { timeStyle: 'short' })

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-5" aria-labelledby="usage-h">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="usage-h" className="text-sm font-bold text-slate-900">AI usage</h3>
        <span className={`rounded-full border px-2.5 py-1 text-[11px] font-semibold ${usage.limit_reached ? 'border-rose-200 bg-rose-50 text-rose-700' : 'border-slate-200 bg-slate-50 text-slate-600'}`}>
          {limited ? `${share}% of today’s allowance` : 'No daily limit'}
        </span>
      </div>
      {limited && (
        <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-slate-100" role="progressbar" aria-label="Today’s AI usage"
          aria-valuenow={share} aria-valuemin={0} aria-valuemax={100}>
          <div className={`h-full rounded-full ${usage.limit_reached ? 'bg-rose-500' : share >= 80 ? 'bg-amber-500' : 'bg-indigo-500'}`} style={{ width: `${share}%` }} />
        </div>
      )}
      <p className="mt-3 text-xs leading-relaxed text-slate-500">
        Today: {of(usage.tokens_today, usage.daily_limit, 'tokens')} and {of(usage.requests_today, usage.daily_request_limit, 'AI requests')}.
        {' '}This month: {n(usage.tokens_this_month)} tokens.{' '}
        {usage.limit_reached
          ? `New tickets go straight to your team until ${resets}.`
          : limited && `If it runs out, tickets go to your team until ${resets}.`}
      </p>
    </section>
  )
}
