import { useState, type FormEvent } from 'react'
import type { Notify } from '../../App'
import { api } from '../../lib/api'
import { ROLE_LABEL } from '../../lib/tickets'
import { relativeTime } from '../../lib/time'
import { Avatar, Button, ConfirmButton, CopyButton, Field } from '../ui'
import { nameOf, type Invite, type Member } from './types'

const ROLES: [string, string][] = [
  ['member', 'Sends requests and sees their own tickets.'],
  ['it_support', 'Answers IT tickets.'],
  ['hr_support', 'Answers HR tickets and approves leave. Admins then no longer see HR tickets.'],
  ['admin', 'Answers tickets and manages people, documents and settings.'],
]

function MemberRow({ m, members, isSelf, token, onToast, onChanged }: {
  m: Member; members: Member[]; isSelf: boolean; token: string; onToast: Notify; onChanged: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [team, setTeam] = useState<string | null>(null)
  const [choosing, setChoosing] = useState(false)
  const [changingRole, setChangingRole] = useState(false)
  const manager = members.find((x) => x.id === m.manager_id)
  const active = m.is_active !== false
  const name = [m.first_name, m.last_name].filter(Boolean).join(' ')
  const who = name || m.email

  async function update(body: { role?: string; is_active?: boolean; team?: string | null; manager_id?: string | null }, done: string) {
    setBusy(true)
    const r = await api(`/orgs/members/${m.id}`, token, { method: 'PATCH', json: body, fallback: 'This person could not be updated.' })
    setBusy(false)
    if (!r.ok) { onToast(r.error, 'error'); return }
    onToast(done, 'success')
    setTeam(null)
    setChoosing(false)
    setChangingRole(false)
    onChanged()
  }

  function saveTeam(e: FormEvent) {
    e.preventDefault()
    const next = (team ?? '').trim() || null
    if (next === (m.team ?? null)) { setTeam(null); return }
    update({ team: next }, next ? `${who} is now in team ${next}.` : `${who} is no longer in a team.`)
  }

  return (
    <li className={`px-5 py-4 sm:px-6 ${active ? '' : 'bg-mist/60'}`}>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <div className="flex min-w-0 flex-1 basis-64 items-center gap-3.5">
          <Avatar first={m.first_name} last={m.last_name} email={m.email} muted={!active} />
          <div className="min-w-0">
            <p className={`truncate font-semibold ${active ? '' : 'text-ink-mute'}`}>{who}{isSelf && <span className="font-normal text-ink-mute"> (you)</span>}</p>
            <p className="truncate text-sm text-ink-mute">{name ? m.email : `Joined ${relativeTime(m.created_at)}`}</p>
          </div>
        </div>
        <p className="w-full pl-[54px] text-sm sm:w-20 sm:pl-0 font-semibold text-ink-soft">{active ? ROLE_LABEL[m.role] : 'Deactivated'}</p>
        <div className="flex flex-wrap items-center gap-2 pl-[42px] sm:w-[370px] xl:w-[490px] sm:justify-end sm:pl-0">
          {active ? (
            <>
              {team === null && (
                <Button variant="quiet" small onClick={() => setTeam(m.team ?? '')} title="The team decides which limited documents this person gets answers from">
                  {m.team ? `Team ${m.team}` : 'Add to a team'}
                </Button>
              )}
              {!choosing && (
                <Button variant="quiet" small onClick={() => setChoosing(true)} title="The manager approves this person’s leave and access requests">
                  {manager ? `Manager ${nameOf(manager)}` : 'Set manager'}
                </Button>
              )}
              {!isSelf && (
                <>
                  {!changingRole && <Button variant="secondary" small disabled={busy} onClick={() => setChangingRole(true)}>Change role</Button>}
                  <ConfirmButton label="Deactivate" ariaLabel={`Deactivate ${who}`} question={`Sign ${m.first_name || 'them'} out and block access?`} confirmLabel="Deactivate" busy={busy}
                    onConfirm={() => update({ is_active: false }, `${who} was deactivated and signed out.`)} />
                </>
              )}
            </>
          ) : !isSelf && <Button variant="secondary" small busy={busy} onClick={() => update({ is_active: true }, `${who} can sign in again.`)}>Reactivate</Button>}
        </div>
      </div>
      {active && changingRole && (
        <fieldset className="reveal mt-3 sm:pl-[54px]" disabled={busy}>
          <legend className="mb-1.5 text-sm font-semibold">What can {who} do?</legend>
          <div className="space-y-1.5">
            {ROLES.map(([role, hint]) => (
              <label key={role} className="flex items-start gap-2.5 text-sm">
                <input type="radio" name={`role-${m.id}`} checked={m.role === role} onChange={() => update({ role }, `${who}: ${ROLE_LABEL[role]}.`)} className="mt-0.5 h-4 w-4 accent-brand-600" />
                <span><span className="font-semibold">{ROLE_LABEL[role]}.</span> <span className="text-ink-mute">{hint}</span></span>
              </label>
            ))}
          </div>
          <Button variant="quiet" small className="mt-2" onClick={() => setChangingRole(false)}>Close</Button>
        </fieldset>
      )}
      {active && choosing && (
        <div className="reveal mt-3 flex flex-wrap items-end gap-2 sm:pl-[54px]">
          <div className="min-w-0 basis-full sm:max-w-[320px] sm:flex-1 sm:basis-0">
            <label htmlFor={`manager-${m.id}`} className="mb-1.5 block text-sm font-semibold">Who approves requests from {who}?</label>
            <select id={`manager-${m.id}`} value={manager?.id ?? ''} disabled={busy} className="field"
              onChange={(e) => {
                const next = members.find((x) => x.id === e.target.value)
                update({ manager_id: next?.id ?? null }, next ? `${nameOf(next)} now approves requests from ${who}.` : `Requests from ${who} no longer go to a manager.`)
              }}>
              <option value="">Nobody in particular (HR support or admins)</option>
              {members.filter((x) => x.id !== m.id && (x.is_active !== false || x.id === m.manager_id)).map((x) => <option key={x.id} value={x.id}>{nameOf(x)}</option>)}
            </select>
          </div>
          <Button variant="quiet" onClick={() => setChoosing(false)}>Close</Button>
        </div>
      )}
      {active && team !== null && (
        <form onSubmit={saveTeam} className="reveal mt-3 flex flex-wrap items-end gap-2 sm:pl-[54px]">
          <div className="min-w-0 basis-full sm:max-w-[260px] sm:flex-1 sm:basis-0">
            <label htmlFor={`team-${m.id}`} className="mb-1.5 block text-sm font-semibold">Team of {who}</label>
            {/* eslint-disable-next-line jsx-a11y/no-autofocus */}
            <input id={`team-${m.id}`} autoFocus value={team} maxLength={50} list="known-teams" placeholder="For example HR" disabled={busy} className="field"
              onChange={(e) => setTeam(e.target.value.replace(/,/g, ''))} onKeyDown={(e) => { if (e.key === 'Escape') setTeam(null) }} />
          </div>
          <Button type="submit" busy={busy}>Save team</Button>
          <Button variant="quiet" onClick={() => setTeam(null)}>Cancel</Button>
        </form>
      )}
    </li>
  )
}

function inviteState(i: Invite): 'open' | 'used' | 'expired' {
  if (i.used_at) return 'used'
  return i.expires_at && new Date(i.expires_at) < new Date() ? 'expired' : 'open'
}

function Invites({ token, invites, onChange, onToast }: { token: string; invites: Invite[]; onChange: (i: Invite[]) => void; onToast: Notify }) {
  const [note, setNote] = useState('')
  const [days, setDays] = useState(7)
  const [creating, setCreating] = useState(false)
  const [revoking, setRevoking] = useState<string | null>(null)

  async function create(e: FormEvent) {
    e.preventDefault()
    setCreating(true)
    const r = await api<Invite>('/admin/invites', token, { method: 'POST', json: { note: note.trim() || null, expires_days: days }, fallback: 'The invite could not be created.' })
    setCreating(false)
    if (!r.ok) { onToast(r.error, 'error'); return }
    onChange([r.data, ...invites])
    setNote('')
    onToast('Invite created. Copy the code and share it.', 'success')
  }

  async function revoke(id: string) {
    setRevoking(id)
    const r = await api(`/admin/invites/${id}`, token, { method: 'DELETE', fallback: 'The invite could not be withdrawn.' })
    setRevoking(null)
    if (!r.ok) { onToast(r.error, 'error'); return }
    onChange(invites.filter((i) => i.id !== id))
    onToast('Invite withdrawn. The code no longer works.', 'success')
  }

  const ordered = [...invites].sort((a, b) => Number(inviteState(a) !== 'open') - Number(inviteState(b) !== 'open'))
  return (
    <section aria-labelledby="invites-h" className="mt-12">
      <h2 id="invites-h" className="heading text-xl">Invites</h2>
      <p className="text-sm text-ink-mute">Each code lets one person join your organisation.</p>
      <form onSubmit={create} className="panel mt-4 flex flex-wrap items-end gap-4 p-5 sm:p-6">
        <Field id="invite-note" label="Who is it for?" placeholder="For example Alice, Marketing" maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} className="min-w-0 flex-1 basis-56" />
        <div className="w-36">
          <label htmlFor="invite-days" className="mb-1.5 block text-sm font-semibold">Works for</label>
          <select id="invite-days" value={days} onChange={(e) => setDays(Number(e.target.value))} className="field">
            {[1, 3, 7, 14, 30].map((d) => <option key={d} value={d}>{d} day{d > 1 ? 's' : ''}</option>)}
          </select>
        </div>
        <Button type="submit" busy={creating}>Create invite</Button>
      </form>
      {invites.length > 0 && (
        <ul className="panel mt-4 divide-y divide-line overflow-hidden">
          {ordered.map((i) => {
            const state = inviteState(i)
            return (
              <li key={i.id} className="flex flex-wrap items-center gap-x-6 gap-y-3 px-5 py-4 sm:px-6">
                <div className="min-w-0 flex-1 basis-56">
                  <p className={`font-semibold ${state === 'open' ? '' : 'text-ink-mute'}`}>{i.note || 'No name given'}</p>
                  <p className="break-words text-sm text-ink-mute">
                    {state === 'used' ? `Used by ${i.used_by_email ?? 'someone'} ${relativeTime(i.used_at!)}`
                      : state === 'expired' ? `Expired ${relativeTime(i.expires_at!)}`
                      : i.expires_at ? `Stops working ${relativeTime(i.expires_at)}` : 'Works until used'}
                  </p>
                </div>
                {state === 'open' && (
                  <div className="flex flex-wrap items-center gap-2">
                    <code className="select-all break-all rounded-md bg-mist px-2.5 py-1.5 font-sans text-[15px] font-semibold tracking-wide">{i.code}</code>
                    <CopyButton text={i.code} label="Copy code" />
                    <ConfirmButton label="Withdraw" question="Stop this code from working?" confirmLabel="Withdraw" busy={revoking === i.id} onConfirm={() => revoke(i.id)} />
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

export default function People({ token, members, invites, knownTeams, currentUserId, onInvitesChange, onChanged, onToast }: {
  token: string; members: Member[]; invites: Invite[]; knownTeams: string[]; currentUserId: string
  onInvitesChange: (i: Invite[]) => void; onChanged: () => void; onToast: Notify
}) {
  return (
    <>
      <datalist id="known-teams">{knownTeams.map((t) => <option key={t} value={t} />)}</datalist>
      <ul className="panel divide-y divide-line overflow-hidden" aria-label="Members">
        {members.map((m) => <MemberRow key={m.id} m={m} members={members} isSelf={m.id === currentUserId} token={token} onToast={onToast} onChanged={onChanged} />)}
      </ul>
      <Invites token={token} invites={invites} onChange={onInvitesChange} onToast={onToast} />
    </>
  )
}
