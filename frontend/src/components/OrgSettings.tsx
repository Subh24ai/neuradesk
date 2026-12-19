import { useEffect, useState } from 'react'
import { apiError } from '../lib/errors'
import UsageCard from './UsageCard'

interface Settings {
  api_url: string | null
  api_secret_set: boolean
  slack_connected: boolean
  support_email: string | null
  escalations_go_to: string | null
}

interface Props {
  token: string
  onToast?: (msg: string, v?: 'success' | 'error' | 'info') => void
}

type Changes = Partial<Record<'api_url' | 'api_secret' | 'slack_webhook_url' | 'support_email', string | null>>

const inputCls = 'w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 placeholder-slate-400 focus:border-indigo-400 focus:outline-none focus:ring-2 focus:ring-indigo-100'

function Field({ id, label, hint, ...input }: { id: string; label: string; hint?: string } & React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-xs font-semibold text-slate-700">{label}</label>
      <input id={id} className={inputCls} aria-describedby={hint ? `${id}-hint` : undefined} {...input} />
      {hint && <p id={`${id}-hint`} className="mt-1 text-[11px] text-slate-500">{hint}</p>}
    </div>
  )
}

/** One settings card: its own form, so saving one never touches the others. */
function Card({ title, status, on, description, error, saving, canSave, onSave, onClear, clearLabel, children }: {
  title: string; status: string; on: boolean; description: string; error: string | null
  saving: boolean; canSave: boolean; onSave: () => void
  onClear?: () => void; clearLabel?: string; children: React.ReactNode
}) {
  return (
    <form onSubmit={(e) => { e.preventDefault(); if (canSave) onSave() }} className="rounded-2xl border border-slate-200 bg-white p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-bold text-slate-900">{title}</h3>
        <span className={`rounded-full border px-2.5 py-1 text-[11px] font-semibold ${on ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-slate-200 bg-slate-50 text-slate-500'}`}>{status}</span>
      </div>
      <p className="mb-4 mt-1 text-xs leading-relaxed text-slate-500">{description}</p>
      <div className="space-y-3">{children}</div>
      {error && <p role="alert" className="mt-3 text-xs font-medium text-red-600">{error}</p>}
      <div className="mt-4 flex gap-2">
        <button type="submit" disabled={!canSave || saving} className="rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-400">
          {saving ? 'Saving…' : 'Save'}
        </button>
        {onClear && (
          <button type="button" onClick={onClear} disabled={saving} className="rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50">
            {clearLabel}
          </button>
        )}
      </div>
    </form>
  )
}

export default function OrgSettings({ token, onToast }: Props) {
  const [saved, setSaved] = useState<Settings | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [apiUrl, setApiUrl] = useState('')
  const [apiSecret, setApiSecret] = useState('')
  const [slack, setSlack] = useState('')
  const [email, setEmail] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<{ card: string; message: string } | null>(null)

  function show(s: Settings) {
    setSaved(s)
    setApiUrl(s.api_url ?? '')
    setEmail(s.support_email ?? '')
    setApiSecret('')
    setSlack('')
  }

  useEffect(() => {
    fetch('/orgs/settings', { headers: { Authorization: `Bearer ${token}` } })
      .then(async (r) => {
        const body = await r.json().catch(() => null)
        if (r.ok) show(body)
        else setLoadError(apiError(body, 'Could not load the settings.'))
      })
      .catch(() => setLoadError('Can’t reach NeuraDesk — check your connection and try again.'))
  }, [token])

  async function save(card: string, changes: Changes, done: string) {
    setBusy(card)
    setError(null)
    try {
      const r = await fetch('/orgs/settings', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify(changes),
      })
      const body = await r.json().catch(() => null)
      if (!r.ok) { setError({ card, message: apiError(body, 'Could not save. Please try again.') }); return }
      const s = body as Settings
      setSaved(s)
      // Only reset the card that was saved; keep unsaved typing in the others.
      if (card === 'api') { setApiUrl(s.api_url ?? ''); setApiSecret('') }
      if (card === 'slack') setSlack('')
      if (card === 'email') setEmail(s.support_email ?? '')
      onToast?.(done, 'success')
    } catch {
      setError({ card, message: 'Can’t reach NeuraDesk — check your connection and try again.' })
    } finally {
      setBusy(null)
    }
  }

  if (loadError) return <p role="alert" className="text-sm text-red-600">{loadError}</p>
  if (!saved) return <div className="h-48 animate-pulse rounded-2xl border border-slate-200 bg-white" />

  const errorFor = (card: string) => (error?.card === card ? error.message : null)
  const urlChanged = apiUrl.trim() !== (saved.api_url ?? '')

  return (
    <div className="space-y-5">
      <UsageCard token={token} />

      <Card title="IT/HR system" on={Boolean(saved.api_url)} status={saved.api_url ? 'Connected to your system' : 'Using the default system'}
        description="Where NeuraDesk sends password resets, access, leave and account requests for your organisation."
        error={errorFor('api')} saving={busy === 'api'}
        canSave={Boolean(apiUrl.trim()) && (apiSecret ? true : urlChanged)}
        onSave={() => save('api', { ...(urlChanged ? { api_url: apiUrl.trim() } : {}), ...(apiSecret ? { api_secret: apiSecret } : {}) }, 'IT/HR system saved')}
        onClear={saved.api_url ? () => save('api', { api_url: null }, 'Your IT/HR system was disconnected') : undefined} clearLabel="Disconnect">
        <Field id="api-url" label="Address" type="url" placeholder="https://itsm.example.com" maxLength={500} value={apiUrl} onChange={(e) => setApiUrl(e.target.value)} />
        <Field id="api-secret" label="Password (API token)" type="password" autoComplete="new-password" value={apiSecret}
          placeholder={saved.api_secret_set ? 'Saved — leave empty to keep it' : ''} maxLength={1000}
          hint="Stored encrypted and never shown again. Enter it again if you change the address." onChange={(e) => setApiSecret(e.target.value)} />
      </Card>

      <Card title="Escalation emails" on={Boolean(saved.support_email)} status={saved.escalations_go_to ? `Sent to ${saved.escalations_go_to}` : 'Nobody is notified'}
        description="Who is emailed when a ticket needs a person. If you leave this empty, your longest-standing admin gets them."
        error={errorFor('email')} saving={busy === 'email'} canSave={Boolean(email.trim()) && email.trim() !== (saved.support_email ?? '')}
        onSave={() => save('email', { support_email: email.trim() }, 'Support email saved')}
        onClear={saved.support_email ? () => save('email', { support_email: null }, 'Support email removed') : undefined} clearLabel="Remove">
        <Field id="support-email" label="Support email" type="email" placeholder="helpdesk@example.com" maxLength={255} value={email} onChange={(e) => setEmail(e.target.value)} />
      </Card>

      <Card title="Slack alerts" on={saved.slack_connected} status={saved.slack_connected ? 'On' : 'Off'}
        description="Posts a message to your Slack channel when a ticket needs a person."
        error={errorFor('slack')} saving={busy === 'slack'} canSave={Boolean(slack.trim())}
        onSave={() => save('slack', { slack_webhook_url: slack.trim() }, 'Slack alerts are on')}
        onClear={saved.slack_connected ? () => save('slack', { slack_webhook_url: null }, 'Slack alerts are off') : undefined} clearLabel="Turn off">
        <Field id="slack-url" label="Slack webhook address" type="password" autoComplete="off" value={slack} maxLength={200}
          placeholder={saved.slack_connected ? 'Saved — paste a new one to replace it' : 'https://hooks.slack.com/services/…'}
          hint="In Slack: Apps → Incoming Webhooks → Add to a channel, then copy the address. Stored encrypted." onChange={(e) => setSlack(e.target.value)} />
      </Card>
    </div>
  )
}
