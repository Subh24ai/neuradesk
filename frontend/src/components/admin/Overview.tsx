import { useState } from 'react'
import type { Notify } from '../../App'
import { PRIORITY_LABEL, categoryLabel, teamLabel } from '../../lib/tickets'
import { relativeTime } from '../../lib/time'
import { Button, Empty, Filters, Icon, Loading, buttonClass } from '../ui'
import Due from './Due'
import ResolvePanel from './ResolvePanel'
import type { Staff, Stats, TicketRow } from './types'
import { useOpenTicket } from './useOpenTicket'

// ── Getting started ──────────────────────────────────────────────────────────

export interface SetupStep { label: string; hint: string; done: boolean; action: string; href: string }

export function Setup({ steps, onHide }: { steps: SetupStep[]; onHide: () => void }) {
  const next = steps.findIndex((s) => !s.done)
  return (
    <section aria-labelledby="setup-h" className="panel mb-8 p-5 sm:p-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 id="setup-h" className="heading text-lg">Get your helpdesk ready</h2>
          <p className="text-sm text-ink-mute">{steps.filter((s) => s.done).length} of {steps.length} done</p>
        </div>
        <Button variant="quiet" small onClick={onHide}>Hide</Button>
      </div>
      <ol className="mt-5 grid gap-5 md:grid-cols-3 md:gap-8">
        {steps.map((s, i) => (
          <li key={s.label} className="flex gap-3">
            <span aria-hidden="true" className={`flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-full text-sm font-bold ${
              s.done ? 'bg-done-600 text-white' : i === next ? 'border-2 border-brand-600 text-brand-700' : 'border-2 border-line text-ink-mute'}`}>
              {s.done ? <Icon name="check" className="h-4 w-4" weight={2.4} /> : i + 1}
            </span>
            <div className="min-w-0">
              <p className="font-semibold">{s.label}{s.done && <span className="sr-only"> (done)</span>}</p>
              <p className="text-sm text-ink-mute">{s.hint}</p>
              {!s.done && <a href={s.href} className={`mt-3 ${buttonClass(i === next ? 'primary' : 'secondary', true)}`}>{s.action}</a>}
            </div>
          </li>
        ))}
      </ol>
    </section>
  )
}

// ── Numbers ──────────────────────────────────────────────────────────────────

export function Figure({ label, value, note, href, urgent }: { label: string; value: string; note: string; href?: string; urgent?: boolean }) {
  const body = (
    <>
      <span className="block text-sm font-semibold">{label}</span>
      <span className="display mt-1 block text-[34px]">{value}</span>
      <span className={`block text-sm ${urgent ? 'text-ink-soft' : 'text-ink-mute'}`}>{note}</span>
    </>
  )
  const cls = `block min-w-0 px-5 py-5 sm:px-6 ${urgent ? 'bg-brass-200/60' : ''}`
  return href ? <a href={href} className={`${cls} transition-colors ${urgent ? 'hover:bg-brass-200' : 'hover:bg-mist'}`}>{body}</a> : <div className={cls}>{body}</div>
}

export function Figures({ stats: s }: { stats: Stats }) {
  const rate = s.total > 0 ? `${Math.round((s.auto_resolved / s.total) * 100)}%` : '0%'
  return (
    <section aria-label="Figures" className="panel mb-10 grid grid-cols-2 overflow-hidden lg:grid-cols-4 [&>*]:border-line [&>*:nth-child(even)]:border-l [&>*:nth-child(n+3)]:border-t lg:[&>*:nth-child(n+2)]:border-l lg:[&>*:nth-child(n+3)]:border-t-0">
      <Figure label="Needs your team" value={String(s.escalated)} urgent={s.escalated > 0} note={s.overdue > 0 ? `${s.overdue} overdue` : s.escalated > 0 ? 'Waiting for a reply' : 'Nothing is waiting'} href="#/admin/tickets/review" />
      <Figure label="Solved by NeuraDesk" value={rate} note={s.total > 0 ? `${s.auto_resolved} of ${s.total} tickets` : 'No tickets yet'} href="#/admin/tickets/resolved" />
      <Figure label="Waiting for approval" value={String(s.awaiting_approval)} note={s.awaiting_confirmation + s.awaiting_details > 0 ? `${s.awaiting_confirmation + s.awaiting_details} more ${s.awaiting_confirmation + s.awaiting_details === 1 ? 'waits' : 'wait'} for the employee` : 'Leave and access requests'} href="#/approvals" />
      <Figure label="All tickets" value={String(s.total)} note={s.failed > 0 ? `${s.failed} failed` : `${s.human_resolved} solved by your team`} href={s.failed > 0 ? '#/admin/tickets/failed' : '#/admin/tickets'} />
    </section>
  )
}

// ── Did this solve it? ───────────────────────────────────────────────────────

/** What employees said about the answers, worst kind of request first. */
export function Solved({ feedback: f }: { feedback: Stats['feedback'] }) {
  const all = f.yes + f.no
  return (
    <section aria-labelledby="solved-h" className="mt-12">
      <h2 id="solved-h" className="heading text-xl">Did this solve it?</h2>
      {all === 0 ? <p className="mt-1 text-ink-mute">Nobody has answered yet. Employees are asked under every answer.</p> : (
        <>
          <p className="text-ink-soft">{Math.round((f.yes / all) * 100)}% said yes ({f.yes} of {all} {all === 1 ? 'answer' : 'answers'}).</p>
          <table className="panel mt-4 w-full overflow-hidden text-left text-sm">
            <thead><tr className="border-b border-line text-ink-mute"><th scope="col" className="px-5 py-3 font-semibold sm:px-6">Kind of request</th><th scope="col" className="w-20 py-3 text-right font-semibold">Yes</th><th scope="col" className="w-24 px-5 py-3 text-right font-semibold sm:px-6">No</th></tr></thead>
            <tbody className="divide-y divide-line">
              {f.by_category.map((c) => (
                <tr key={c.category}><th scope="row" className="px-5 py-3 font-medium sm:px-6">{categoryLabel(c.category)}</th><td className="py-3 text-right tabular-nums">{c.yes}</td><td className={`px-5 py-3 text-right tabular-nums sm:px-6 ${c.no > 0 ? 'font-semibold' : ''}`}>{c.no}</td></tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </section>
  )
}

// ── Review queue ─────────────────────────────────────────────────────────────

const PRIORITIES = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'] as const
const priorityOf = (t: TicketRow): string => {
  const p = (t.priority ?? '').toUpperCase()
  return p in PRIORITY_LABEL ? p : 'MEDIUM'
}

/** Highest priority first, then oldest first: the order to work in. */
const triageOrder = (a: TicketRow, b: TicketRow) =>
  PRIORITIES.indexOf(priorityOf(a) as 'LOW') - PRIORITIES.indexOf(priorityOf(b) as 'LOW') || new Date(a.created_at).getTime() - new Date(b.created_at).getTime()

/** Four bars, more of them filled the more urgent it is. */
function Priority({ value }: { value: string }) {
  const level = 4 - PRIORITIES.indexOf(value as 'LOW')
  const hot = level >= 3
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap font-semibold ${hot ? 'text-danger-700' : 'text-ink-soft'}`}>
      <span aria-hidden="true" className="flex items-end gap-[2px]">
        {[1, 2, 3, 4].map((n) => <span key={n} style={{ height: 3 + n * 2.5 }} className={`w-[3px] rounded-sm ${n <= level ? (hot ? 'bg-danger-600' : 'bg-ink-soft') : 'bg-line'}`} />)}
      </span>
      {PRIORITY_LABEL[value]}
    </span>
  )
}

export function ReviewQueue({ tickets: waiting, staff, desks, knownTeams, total, loading, token, onToast, onChanged }: {
  tickets: TicketRow[]; staff: Staff[]; desks: string[]; knownTeams: string[]; total: number; loading: boolean; token: string; onToast: Notify; onChanged: () => void
}) {
  const { rows: tickets, openId, toggle, close } = useOpenTicket(waiting)
  const [wanted, setWanted] = useState('')
  const count = (p: string) => tickets.filter((t) => priorityOf(t) === p).length
  // Back to all once the last ticket of the chosen priority is done.
  const priority = wanted && count(wanted) > 0 ? wanted : ''
  const shown = tickets.filter((t) => !priority || priorityOf(t) === priority).sort(triageOrder)
  const present = PRIORITIES.filter((p) => count(p) > 0)

  return (
    <section aria-labelledby="queue-h">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
        <div>
          <h2 id="queue-h" className="heading text-xl">Needs your team</h2>
          {tickets.length > 0 && (
            <p className="text-sm text-ink-mute">
              Most urgent first, then longest waiting.
              {total > tickets.length && ` Showing ${tickets.length} of ${total}.`}
            </p>
          )}
        </div>
        {present.length > 1 && (
          <Filters label="Priority" value={priority} onChange={setWanted}
            options={[{ key: '', label: 'All', count: tickets.length }, ...present.map((p) => ({ key: p, label: PRIORITY_LABEL[p], count: count(p) }))]} />
        )}
      </div>
      {loading ? <Loading rows={3} /> : tickets.length === 0 ? (
        <Empty icon="check" title="Nothing is waiting for you">New tickets that need a person appear here by themselves.</Empty>
      ) : (
        <ul className="panel divide-y divide-line overflow-hidden">
          {shown.map((t) => {
            const isOpen = openId === t.ticket_id
            return (
              <li key={t.ticket_id}>
                <button type="button" onClick={() => toggle(t)} aria-expanded={isOpen} className="flex w-full items-start gap-4 px-5 py-4 text-left transition-colors hover:bg-mist/70 sm:px-6">
                  <span className="min-w-0 flex-1">
                    <span className={`block text-[17px] font-semibold leading-snug ${isOpen ? 'whitespace-pre-line break-words' : 'line-clamp-2'}`}>{t.raw_text ?? 'Request'}</span>
                    <span className="mt-1.5 flex flex-wrap items-center gap-x-5 gap-y-1 text-sm text-ink-mute">
                      <Priority value={priorityOf(t)} />
                      <span className="break-all">{t.user_email ?? 'Unknown employee'}</span>
                      <span>Sent {relativeTime(t.created_at)}</span>
                      <Due ticket={t} />
                      <span>For {t.desk === 'hr' ? 'the HR team' : teamLabel(t.assignee_group).toLowerCase()}</span>
                      {t.category && t.category !== 'unknown' && <span>{categoryLabel(t.category)}</span>}
                    </span>
                  </span>
                  <Icon name="chevron" className={`mt-1.5 h-4 w-4 text-ink-mute transition-transform duration-200 ${isOpen ? 'rotate-180' : ''}`} weight={2} />
                </button>
                {isOpen && <ResolvePanel ticket={t} staff={staff} desks={desks} knownTeams={knownTeams} token={token} onChanged={onChanged} onToast={onToast} onDone={() => { close(); onChanged() }} />}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
