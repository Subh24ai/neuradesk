import { useState } from 'react'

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
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor={id} className="text-xs font-semibold text-slate-700">Who can get answers from this?</label>
        <select
          id={id}
          value={value.audience}
          disabled={disabled}
          onChange={(e) => onChange({ ...value, audience: e.target.value as Audience['audience'] })}
          className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 focus:outline-none focus:ring-2 focus:ring-indigo-500"
        >
          <option value="everyone">Everyone</option>
          <option value="teams">Certain teams</option>
          <option value="admins">Admins only</option>
        </select>
      </div>
      {value.audience === 'teams' && (
        <div className="flex flex-wrap items-center gap-1.5">
          {options.map((t) => (
            <button
              key={t}
              type="button"
              aria-pressed={picked(t)}
              disabled={disabled}
              onClick={() => toggle(t)}
              className={`rounded-full border px-3 py-1.5 text-xs font-semibold ${picked(t) ? 'border-indigo-600 bg-indigo-600 text-white' : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'}`}
            >
              {t}
            </button>
          ))}
          <input
            type="text"
            value={draft}
            maxLength={50}
            disabled={disabled}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addDraft() } }}
            onBlur={addDraft}
            placeholder="Add a team, e.g. HR"
            aria-label="Add a team"
            className="w-40 rounded-full border border-dashed border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 placeholder-slate-500 focus:border-indigo-400 focus:outline-none focus:ring-2 focus:ring-indigo-100"
          />
          <p className="w-full text-[11px] text-slate-500">
            Set each person’s team under People. Admins can always use every document.
          </p>
        </div>
      )}
    </div>
  )
}
