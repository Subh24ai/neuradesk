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
}

type Changes = Partial<Record<'api_url' | 'api_secret' | 'slack_webhook_url' | 'support_email', string | null>>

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
    onToast(done, 'success')
  }

  if (loadError) return <Notice tone="error" action={<Button variant="secondary" small onClick={load}>Try again</Button>}>{loadError}</Notice>
  if (!saved) return <Loading rows={3} />

  const errorFor = (card: string) => (error?.card === card ? error.message : null)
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
        description="Who is emailed when a ticket needs a person. If you leave this empty, your longest-standing admin gets them."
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
    </div>
  )
}
