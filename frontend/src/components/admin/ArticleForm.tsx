import { useState, type FormEvent } from 'react'
import type { Notify } from '../../App'
import { api } from '../../lib/api'
import AudiencePicker, { EVERYONE, isComplete, type Audience } from '../AudiencePicker'
import { Button, Field, Notice } from '../ui'

/** Save a good answer as a document, so NeuraDesk answers the question next time. */
export default function ArticleForm({ ticketId, question, reply, token, knownTeams, onSaved, onCancel, onToast }: {
  ticketId: string; question: string; reply: string; token: string; knownTeams: string[]
  onSaved: () => void; onCancel: () => void; onToast: Notify
}) {
  const [title, setTitle] = useState(question.split('\n')[0].slice(0, 120))
  const [content, setContent] = useState(reply)
  const [who, setWho] = useState<Audience>(EVERYONE)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function save(e: FormEvent) {
    e.preventDefault()
    setSaving(true)
    setError(null)
    const r = await api<{ security_warning: string | null }>(`/admin/tickets/${ticketId}/article`, token, {
      method: 'POST', json: { title: title.trim(), content: content.trim(), ...who }, fallback: 'The article could not be saved.',
    })
    setSaving(false)
    if (!r.ok) { setError(r.error); return }
    onToast(r.data.security_warning ? 'Article saved with a warning: some of its text looks like instructions to the AI.' : 'Article saved. NeuraDesk will answer from it.', r.data.security_warning ? 'info' : 'success')
    onSaved()
  }

  return (
    <form onSubmit={save} className="reveal space-y-4 rounded-xl border border-line bg-mist/50 p-5">
      <Notice tone="info">Write it for everyone who may read it. Leave out names and anything private.</Notice>
      <Field id={`article-title-${ticketId}`} label="Question or title" maxLength={255} required value={title} onChange={(e) => setTitle(e.target.value)} />
      <div>
        <label htmlFor={`article-${ticketId}`} className="mb-1.5 block text-sm font-semibold">Answer</label>
        <textarea id={`article-${ticketId}`} rows={5} value={content} onChange={(e) => setContent(e.target.value)} placeholder="The full answer, with the steps to follow." className="field resize-y" />
      </div>
      <AudiencePicker id={`article-who-${ticketId}`} value={who} onChange={setWho} knownTeams={knownTeams} disabled={saving} />
      {error && <p role="alert" className="text-sm font-medium text-danger-700">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" busy={saving} disabled={!title.trim() || content.trim().length < 10 || !isComplete(who)}>Save article</Button>
        <Button variant="quiet" onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  )
}
