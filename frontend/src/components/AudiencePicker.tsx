import { useState } from 'react'
import { Icon } from './ui'

export interface Audience {
  audience: 'everyone' | 'admins' | 'teams'
  teams: string[]
}

export const EVERYONE: Audience = { audience: 'everyone', teams: [] }

/** True when the choice can be saved ("certain teams" needs at least one). */
export function isComplete(a: Audience): boolean {
  return a.audience !== 'teams' || a.teams.length > 0
}

export function audienceLabel(a: Audience): string {
  if (a.audience === 'admins') return 'Admins only'
  return a.audience === 'teams' ? `Only ${a.teams.join(', ')}` : 'Everyone'
}

const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase()

/** Choose who may get answers from a document. */
export default function AudiencePicker({ id, value, onChange, knownTeams, disabled }: {
  id: string
  value: Audience
  onChange: (a: Audience) => void
  /** Teams people already belong to, offered as buttons. */
  knownTeams: string[]
  disabled?: boolean
}) {
  const [draft, setDraft] = useState('')
  const options = [...knownTeams, ...value.teams.filter((t) => !knownTeams.some((k) => same(k, t)))]
  const picked = (t: string) => value.teams.some((v) => same(v, t))

  function toggle(team: string) {
    onChange({ ...value, teams: picked(team) ? value.teams.filter((t) => !same(t, team)) : [...value.teams, team] })
  }

  function addDraft() {
    const team = draft.replace(/,/g, ' ').trim()
    if (team && !picked(team)) onChange({ ...value, teams: [...value.teams, team] })
    setDraft('')
  }

  return (
    <div className="space-y-3">
      <div>
        <label htmlFor={id} className="mb-1.5 block text-sm font-semibold">Who can get answers from this?</label>
        <select id={id} value={value.audience} disabled={disabled} className="field sm:max-w-[260px]"
          onChange={(e) => onChange({ ...value, audience: e.target.value as Audience['audience'] })}>
          <option value="everyone">Everyone</option>
          <option value="teams">Certain teams</option>
          <option value="admins">Admins only</option>
        </select>
      </div>
      {value.audience === 'teams' && (
        <div className="reveal">
          <div className="flex flex-wrap items-center gap-2">
            {options.map((t) => (
              <button key={t} type="button" aria-pressed={picked(t)} disabled={disabled} onClick={() => toggle(t)}
                className={`inline-flex min-h-[40px] items-center gap-1.5 rounded-lg border px-3.5 text-sm font-semibold transition-colors ${
                  picked(t) ? 'border-brand-600 bg-brand-600 text-white' : 'border-line-strong bg-white text-ink-soft hover:border-ink-mute'}`}>
                {picked(t) && <Icon name="check" className="h-4 w-4" weight={2.4} />}{t}
              </button>
            ))}
            <input type="text" value={draft} maxLength={50} disabled={disabled} onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addDraft() } }} onBlur={addDraft}
              placeholder="Add a team" aria-label="Add a team" className="field !w-40 !py-2" />
          </div>
          <p className="mt-2 text-sm text-ink-mute">Set each person’s team under People. Admins can always use every document.</p>
        </div>
      )}
    </div>
  )
}
