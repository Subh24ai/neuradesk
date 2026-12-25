import { type ReactNode, useCallback, useEffect, useRef, useState } from 'react'
import type { Notify } from '../App'
import { api } from '../lib/api'
import type { Actions } from '../lib/tickets'
import { Button, Field, Icon, Loading, Notice, PasswordField, Section } from './ui'
import UsageCard from './UsageCard'

interface Settings {
  api_url: string | null
  api_secret_set: boolean
  actions: Actions
  slack_connected: boolean
  support_email: string | null
  escalations_go_to: string | null
  /** Who hears about HR tickets. */
  hr_escalations_go_to: string | null
  /** Someone has the HR support role, so admins don't see HR tickets. */
  hr_private: boolean
  auto_approve_leave_days: number | null
  auto_approve_access: string[]
  approval_timeout_hours: number
  response_hours: Record<Level, number>
  keep_screenshots_days: number | null
  keep_tickets_days: number | null
}

type Level = 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW'
const LEVELS: [Level, string][] = [['CRITICAL', 'Critical'], ['HIGH', 'High'], ['MEDIUM', 'Medium'], ['LOW', 'Low']]

/** What is typed in the rule fields. Empty means: no such rule. */
interface Rules { leave: string; access: string; wait: string; hours: Record<Level, string>; shots: string; tickets: string }

const rulesOf = (s: Settings): Rules => ({
  leave: String(s.auto_approve_leave_days ?? ''), access: s.auto_approve_access.join(', '), wait: String(s.approval_timeout_hours),
  hours: Object.fromEntries(LEVELS.map(([l]) => [l, String(s.response_hours[l])])) as Rules['hours'],
  shots: String(s.keep_screenshots_days ?? ''), tickets: String(s.keep_tickets_days ?? ''),
})
const num = (v: string) => (v.trim() ? Number(v) : null)

type Changes = Partial<Record<'api_url' | 'api_secret' | 'slack_webhook_url' | 'support_email', string | null>>
  & Partial<Pick<Settings, 'auto_approve_leave_days' | 'keep_screenshots_days' | 'keep_tickets_days'>>
  & { auto_approve_access?: string[]; approval_timeout_hours?: number | null; response_hours?: Partial<Record<Level, number>> }

/** One setting with its own form, so saving one never touches the others. */
function Setting({ title, status, on, description, error, saving, canSave, onSave, onClear, clearLabel, children }: {
  title: string; status: string; on: boolean; description: string; error: string | null
  saving: boolean; canSave: boolean; onSave: () => void
  onClear?: () => void; clearLabel?: string; children: ReactNode
}) {
  return (
    <Section title={title} description={description}>
      <form onSubmit={(e) => { e.preventDefault(); if (canSave) onSave() }} className="panel p-5 sm:p-6">
        <p className={`mb-5 flex items-center gap-2 font-semibold ${on ? 'text-done-700' : 'text-ink-mute'}`}>
          <Icon name={on ? 'check' : 'info'} className="h-[18px] w-[18px]" weight={2} /><span className="min-w-0 break-words">{status}</span>
        </p>
        <div className="space-y-5">{children}</div>
        {error && <div className="mt-5"><Notice tone="error">{error}</Notice></div>}
        <div className="mt-6 flex flex-wrap gap-2">
          <Button type="submit" busy={saving} disabled={!canSave}>Save</Button>
          {onClear && <Button variant="dangerQuiet" onClick={onClear} disabled={saving}>{clearLabel}</Button>}
        </div>
      </form>
    </Section>
  )
}

export default function OrgSettings({ token, onToast }: { token: string; onToast: Notify }) {
  const [saved, setSaved] = useState<Settings | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [apiUrl, setApiUrl] = useState('')
  const [apiSecret, setApiSecret] = useState('')
  const [slack, setSlack] = useState('')
  const [email, setEmail] = useState('')
  const [rules, setRules] = useState<Rules | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<{ card: string; message: string } | null>(null)

  const filled = useRef(false)

  const load = useCallback(async () => {
    setLoadError(null)
    const r = await api<Settings>('/orgs/settings', token, { fallback: 'The settings could not be loaded.' })
    if (!r.ok) { setLoadError(r.error); return }
    setSaved(r.data)
    // This runs again when the sign-in is renewed; never replace what is being typed.
    if (filled.current) return
    filled.current = true
    setApiUrl(r.data.api_url ?? '')
    setEmail(r.data.support_email ?? '')
    setRules(rulesOf(r.data))
  }, [token])
  useEffect(() => { load() }, [load])

  async function save(card: string, changes: Changes, done: string) {
    setBusy(card)
    setError(null)
    const r = await api<Settings>('/orgs/settings', token, { method: 'PATCH', json: changes, fallback: 'This could not be saved.' })
    setBusy(null)
    if (!r.ok) { setError({ card, message: r.error }); return }
    setSaved(r.data)
    // Only the setting that was saved is reset; typing in the others is kept.
    if (card === 'api') { setApiUrl(r.data.api_url ?? ''); setApiSecret('') }
    if (card === 'slack') setSlack('')
    if (card === 'email') setEmail(r.data.support_email ?? '')
    const now = rulesOf(r.data)
    if (card === 'approvals') setRules((p) => p && { ...p, leave: now.leave, access: now.access, wait: now.wait })
    if (card === 'targets') setRules((p) => p && { ...p, hours: now.hours })
    if (card === 'retention') setRules((p) => p && { ...p, shots: now.shots, tickets: now.tickets })
    onToast(done, 'success')
  }

  if (loadError) return <Notice tone="error" action={<Button variant="secondary" small onClick={load}>Try again</Button>}>{loadError}</Notice>
  if (!saved || !rules) return <Loading rows={3} />

  const errorFor = (card: string) => (error?.card === card ? error.message : null)
  const before = rulesOf(saved)
  const set = (changes: Partial<Rules>) => setRules((p) => p && { ...p, ...changes })
  const noApproval = [saved.auto_approve_leave_days && `leave up to ${saved.auto_approve_leave_days} working ${saved.auto_approve_leave_days === 1 ? 'day' : 'days'}`,
    saved.auto_approve_access.length > 0 && `access to ${saved.auto_approve_access.join(', ')}`].filter(Boolean).join(' and ')
  const deletes = [saved.keep_screenshots_days && `Screenshots are deleted after ${saved.keep_screenshots_days} days`, saved.keep_tickets_days && `closed tickets after ${saved.keep_tickets_days} days`].filter(Boolean).join(', ')
  const urlChanged = apiUrl.trim() !== (saved.api_url ?? '')

  return (
    <div>
      <UsageCard token={token} />

      <Setting title="IT/HR system" on={Boolean(saved.api_url)} status={saved.api_url ? 'Connected to your system' : saved.actions === 'demo' ? 'Demo mode: actions are only simulated' : 'Not connected: your team handles these requests'}
        description="Where NeuraDesk sends password resets, access, leave and account requests for your organisation."
        error={errorFor('api')} saving={busy === 'api'}
        canSave={Boolean(apiUrl.trim()) && (apiSecret ? true : urlChanged)}
        onSave={() => save('api', { ...(urlChanged ? { api_url: apiUrl.trim() } : {}), ...(apiSecret ? { api_secret: apiSecret } : {}) }, 'IT/HR system saved.')}
        onClear={saved.api_url ? () => save('api', { api_url: null }, 'Your IT/HR system was disconnected.') : undefined} clearLabel="Disconnect">
        <Field id="api-url" label="Address" type="url" placeholder="https://itsm.example.com" maxLength={500} value={apiUrl} onChange={(e) => setApiUrl(e.target.value)} />
        <PasswordField id="api-secret" label="Password or API token" autoComplete="new-password" value={apiSecret}
          placeholder={saved.api_secret_set ? 'Saved. Leave empty to keep it' : ''} maxLength={1000}
          hint="Stored encrypted and never shown again. Enter it again if you change the address." onChange={(e) => setApiSecret(e.target.value)} />
      </Setting>

      <Setting title="Escalation emails" on={Boolean(saved.support_email)} status={saved.escalations_go_to ? `Sent to ${saved.escalations_go_to}` : 'Nobody is emailed'}
        description={`Who is emailed when a ticket needs a person. If you leave this empty, your longest-standing admin gets them.${saved.hr_private && saved.hr_escalations_go_to ? ` HR tickets are private, so those emails go to ${saved.hr_escalations_go_to}.` : ''}`}
        error={errorFor('email')} saving={busy === 'email'} canSave={Boolean(email.trim()) && email.trim() !== (saved.support_email ?? '')}
        onSave={() => save('email', { support_email: email.trim() }, 'Support email saved.')}
        onClear={saved.support_email ? () => save('email', { support_email: null }, 'Support email removed.') : undefined} clearLabel="Remove">
        <Field id="support-email" label="Support email" type="email" placeholder="helpdesk@example.com" maxLength={255} value={email} onChange={(e) => setEmail(e.target.value)} />
      </Setting>

      <Setting title="Slack alerts" on={saved.slack_connected} status={saved.slack_connected ? 'On' : 'Off'}
        description="Posts a message to your Slack channel when a ticket needs a person."
        error={errorFor('slack')} saving={busy === 'slack'} canSave={Boolean(slack.trim())}
        onSave={() => save('slack', { slack_webhook_url: slack.trim() }, 'Slack alerts are on.')}
        onClear={saved.slack_connected ? () => save('slack', { slack_webhook_url: null }, 'Slack alerts are off.') : undefined} clearLabel="Turn off">
        <PasswordField id="slack-url" label="Slack webhook address" autoComplete="off" value={slack} maxLength={200}
          placeholder={saved.slack_connected ? 'Saved. Paste a new one to replace it' : 'https://hooks.slack.com/services/…'}
          hint="In Slack, open Apps, then Incoming Webhooks, add one to a channel and copy its address. Stored encrypted." onChange={(e) => setSlack(e.target.value)} />
      </Setting>

      <Setting title="Approvals" on status={noApproval ? `Without approval: ${noApproval}` : 'Every leave and access request needs approval'}
        description="The employee’s manager decides, or HR support or an admin if they have none. Set managers under People. Nobody can approve their own request."
        error={errorFor('approvals')} saving={busy === 'approvals'}
        canSave={rules.leave !== before.leave || rules.access !== before.access || rules.wait !== before.wait}
        onSave={() => save('approvals', {
          auto_approve_leave_days: num(rules.leave) || null,
          auto_approve_access: rules.access.split(',').map((x) => x.trim()).filter(Boolean),
          approval_timeout_hours: num(rules.wait),
        }, 'Approval rules saved.')}>
        <Field id="auto-leave" label="Leave without approval, up to (working days)" type="number" min={0} value={rules.leave} placeholder="None"
          hint="Leave empty if all leave needs approval." onChange={(e) => set({ leave: e.target.value })} />
        <Field id="auto-access" label="Access without approval to" value={rules.access} placeholder="For example Jira, Slack"
          hint="Names of systems, separated by commas. Admin rights, production and payroll always go to a person." onChange={(e) => set({ access: e.target.value })} />
        <Field id="approval-wait" label="Pass on if nobody decides within (hours)" type="number" min={1} max={720} value={rules.wait}
          hint="From the manager to HR support or the admins, and from them to your support team." onChange={(e) => set({ wait: e.target.value })} />
      </Setting>

      <Setting title="Response targets" on status={LEVELS.map(([l, name]) => `${name} ${saved.response_hours[l]} h`).join(', ')}
        description="How soon your team should first answer a ticket that needs a person. When one is overdue, the team is told once. The hours run day and night."
        error={errorFor('targets')} saving={busy === 'targets'} canSave={LEVELS.some(([l]) => rules.hours[l] !== before.hours[l]) && LEVELS.every(([l]) => rules.hours[l].trim())}
        onSave={() => save('targets', { response_hours: Object.fromEntries(LEVELS.map(([l]) => [l, Number(rules.hours[l])])) }, 'Response targets saved.')}>
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          {LEVELS.map(([l, name]) => (
            <Field key={l} id={`target-${l}`} label={`${name} (hours)`} type="number" min={1} max={720} value={rules.hours[l]} onChange={(e) => set({ hours: { ...rules.hours, [l]: e.target.value } })} />
          ))}
        </div>
      </Setting>

      <Setting title="Delete old data" on={Boolean(deletes)} status={deletes ? deletes[0].toUpperCase() + deletes.slice(1) : 'Off: everything is kept'}
        description="Counted from the day a ticket was closed. Open tickets are never deleted. Deleted data can’t be brought back."
        error={errorFor('retention')} saving={busy === 'retention'} canSave={rules.shots !== before.shots || rules.tickets !== before.tickets}
        onSave={() => save('retention', { keep_screenshots_days: num(rules.shots), keep_tickets_days: num(rules.tickets) }, 'Saved. Old data is deleted from now on.')}
        onClear={deletes ? () => save('retention', { keep_screenshots_days: null, keep_tickets_days: null }, 'Nothing more is deleted.') : undefined} clearLabel="Keep everything">
        <Field id="keep-shots" label="Delete screenshots after (days)" type="number" min={1} max={3650} value={rules.shots} placeholder="Never" onChange={(e) => set({ shots: e.target.value })} />
        <Field id="keep-tickets" label="Delete closed tickets after (days)" type="number" min={30} max={3650} value={rules.tickets} placeholder="Never"
          hint="At least 30. The ticket goes with its messages and approvals; the activity log stays." onChange={(e) => set({ tickets: e.target.value })} />
      </Setting>
    </div>
  )
}
