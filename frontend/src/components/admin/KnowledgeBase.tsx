import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import type { Notify } from '../../App'
import { api } from '../../lib/api'
import { relativeTime } from '../../lib/time'
import AudiencePicker, { EVERYONE, audienceLabel, isComplete, type Audience } from '../AudiencePicker'
import { Button, Choice, ConfirmButton, Empty, Field, Icon, Loading, Notice, SearchBox, Spinner } from '../ui'
import type { KbDoc } from './types'

const TYPES = ['pdf', 'docx', 'md', 'txt']
const MAX_MB = 10

/** One chosen file, waiting for or going through the upload. */
interface QueueItem {
  id: string
  file: File
  title: string
  status: 'ready' | 'uploading' | 'done' | 'error'
  error?: string
  /** A document with this file name or title is already there. */
  duplicate?: boolean
}

const fileExt = (name: string) => (name.includes('.') ? name.split('.').pop()!.toLowerCase() : '')
const count = (n: number) => `${n} document${n === 1 ? '' : 's'}`

export default function KnowledgeBase({ token, knownTeams, onToast, onCountChange }: {
  token: string; knownTeams: string[]; onToast: Notify
  /** Tells the getting-started list how many documents there are. */
  onCountChange: (count: number) => void
}) {
  const [docs, setDocs] = useState<KbDoc[] | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [mode, setMode] = useState<'upload' | 'write'>('upload')
  const [find, setFind] = useState('')
  const [title, setTitle] = useState('')
  const [content, setContent] = useState('')
  const [saving, setSaving] = useState(false)
  const [writeError, setWriteError] = useState<string | null>(null)
  const [who, setWho] = useState<Audience>(EVERYONE)
  const [editing, setEditing] = useState<{ id: string; who: Audience } | null>(null)
  const [savingWho, setSavingWho] = useState(false)
  const [deleting, setDeleting] = useState<string | null>(null)
  const [queue, setQueue] = useState<QueueItem[]>([])
  const [uploading, setUploading] = useState(false)
  const [dragging, setDragging] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)

  const load = useCallback(async () => {
    const r = await api<{ docs: KbDoc[] }>('/admin/kb', token)
    if (r.ok) { setDocs(r.data.docs); setLoadError(null) } else setLoadError(r.error)
  }, [token])
  useEffect(() => { load() }, [load])
  useEffect(() => { if (docs) onCountChange(docs.length) }, [docs, onCountChange])

  const addDoc = (doc: KbDoc) => setDocs((p) => [doc, ...(p ?? [])])

  async function write(e: FormEvent) {
    e.preventDefault()
    setSaving(true)
    setWriteError(null)
    const r = await api<KbDoc>('/admin/kb', token, { method: 'POST', json: { title: title.trim(), content: content.trim(), ...who }, fallback: 'The document could not be added.' })
    setSaving(false)
    if (!r.ok) { setWriteError(r.error); return }
    addDoc(r.data)
    setTitle('')
    setContent('')
    onToast(r.data.security_warning ? 'Document added with a warning. See the list below.' : 'Document added.', r.data.security_warning ? 'info' : 'success')
  }

  /** Check and queue the chosen files; refused ones stay visible with the reason. */
  function addFiles(files: FileList) {
    const known = new Set((docs ?? []).flatMap((d) => [d.file_name?.toLowerCase(), d.title.toLowerCase()]))
    // Copy now: a FileList empties itself when the field is reset below.
    const picked = Array.from(files)
    setQueue((prev) => {
      const next = [...prev]
      for (const file of picked) {
        const id = `${file.name}-${file.size}-${file.lastModified}`
        if (next.some((q) => q.id === id)) continue // picked twice
        const ext = fileExt(file.name)
        const name = file.name.replace(/\.[^.]+$/, '')
        const error = !TYPES.includes(ext) ? `${ext ? `.${ext} files` : 'Files without a type'} can’t be read. Use PDF, Word (.docx), Markdown or text.`
          : file.size > MAX_MB * 1_048_576 ? `This file is ${(file.size / 1_048_576).toFixed(1)} MB. The most is ${MAX_MB} MB.`
          : file.size === 0 ? 'This file is empty.' : undefined
        next.push({ id, file, title: name, error, status: error ? 'error' : 'ready', duplicate: !error && (known.has(file.name.toLowerCase()) || known.has(name.toLowerCase())) })
      }
      return next
    })
    if (fileRef.current) fileRef.current.value = '' // the same file can be picked again
  }

  const patch = (id: string, change: Partial<QueueItem>) => setQueue((p) => p.map((q) => (q.id === id ? { ...q, ...change } : q)))

  async function upload() {
    const ready = queue.filter((q) => q.status === 'ready')
    setUploading(true)
    let added = 0
    let warned = 0
    // One at a time: steady for the server, and the progress is easy to follow.
    for (const item of ready) {
      patch(item.id, { status: 'uploading' })
      const form = new FormData()
      form.append('file', item.file)
      if (item.title.trim()) form.append('title', item.title.trim())
      form.append('audience', who.audience)
      form.append('teams', who.teams.join(','))
      const r = await api<KbDoc>('/admin/kb/upload', token, { method: 'POST', form, fallback: 'This file could not be added.' })
      if (r.ok) {
        addDoc(r.data)
        added++
        if (r.data.security_warning) warned++
        patch(item.id, { status: 'done' })
      } else patch(item.id, { status: 'error', error: r.error })
    }
    setUploading(false)
    setQueue((p) => p.filter((q) => q.status !== 'done')) // failures stay, with their reason
    const failed = ready.length - added
    if (failed) onToast(`${count(added)} added, ${failed} failed. The list says why.`, added ? 'info' : 'error')
    else if (warned) onToast(`${count(added)} added, ${warned} with a warning. See the list below.`, 'info')
    else onToast(`${count(added)} added.`, 'success')
  }

  async function saveWho() {
    if (!editing) return
    setSavingWho(true)
    const r = await api<KbDoc>(`/admin/kb/${editing.id}`, token, { method: 'PATCH', json: editing.who, fallback: 'The change could not be saved.' })
    setSavingWho(false)
    if (!r.ok) { onToast(r.error, 'error'); return }
    setDocs((p) => (p ?? []).map((d) => (d.id === editing.id ? r.data : d)))
    setEditing(null)
    onToast('Saved. It applies to new tickets.', 'success')
  }

  async function remove(id: string) {
    setDeleting(id)
    const r = await api(`/admin/kb/${id}`, token, { method: 'DELETE', fallback: 'The document could not be deleted.' })
    setDeleting(null)
    if (!r.ok && r.status !== 404) { onToast(r.error, 'error'); return }
    setDocs((p) => (p ?? []).filter((d) => d.id !== id))
    onToast('Document deleted.', 'success')
  }

  const readyCount = queue.filter((q) => q.status === 'ready').length
  const needle = find.trim().toLowerCase()
  const shown = (docs ?? []).filter((d) => !needle || `${d.title} ${d.file_name ?? ''} ${d.content}`.toLowerCase().includes(needle))

  return (
    <>
      <section aria-labelledby="add-h" className="panel mb-10 p-5 sm:p-6">
        <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
          <h2 id="add-h" className="heading text-lg">Add documents</h2>
          <Choice label="How to add it" value={mode} onChange={setMode} options={[{ value: 'upload', label: 'Upload files' }, { value: 'write', label: 'Write it here' }]} />
        </div>

        {mode === 'write' ? (
          <form onSubmit={write} className="space-y-5">
            <Field id="kb-title" label="Title" required maxLength={255} placeholder="For example VPN set-up guide" value={title} onChange={(e) => setTitle(e.target.value)} />
            <div>
              <label htmlFor="kb-content" className="mb-1.5 block text-sm font-semibold">Text</label>
              <textarea id="kb-content" required rows={7} value={content} onChange={(e) => setContent(e.target.value)} placeholder="Paste a policy, guide or procedure" className="field resize-y" />
            </div>
            <AudiencePicker id="kb-who-write" value={who} onChange={setWho} knownTeams={knownTeams} disabled={saving} />
            {writeError && <Notice tone="error">{writeError}</Notice>}
            <Button type="submit" busy={saving} disabled={!title.trim() || !content.trim() || !isComplete(who)}>Add document</Button>
          </form>
        ) : (
          <div className="space-y-5">
            <button type="button" onClick={() => fileRef.current?.click()}
              onDragOver={(e) => { e.preventDefault(); setDragging(true) }}
              onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragging(false) }}
              onDrop={(e) => { e.preventDefault(); setDragging(false); if (e.dataTransfer.files.length) addFiles(e.dataTransfer.files) }}
              className={`block w-full rounded-xl border-2 border-dashed px-5 text-center transition-colors ${queue.length ? 'py-4' : 'py-9'} ${
                dragging ? 'border-brand-600 bg-brand-50' : 'border-line-strong hover:border-brand-600 hover:bg-mist/60'}`}>
              {!queue.length && <Icon name="upload" className="mx-auto mb-2 h-7 w-7 text-brand-600" />}
              <span className="block font-semibold">{queue.length ? 'Add more files' : 'Choose files, or drop them here'}</span>
              {!queue.length && <span className="block text-sm text-ink-mute">PDF, Word, Markdown or text, up to {MAX_MB} MB each</span>}
            </button>
            <input ref={fileRef} type="file" multiple accept={TYPES.map((t) => `.${t}`).join(',')} aria-label="Choose files to upload" tabIndex={-1} className="hidden"
              onChange={(e) => { if (e.target.files?.length) addFiles(e.target.files) }} />

            {queue.length > 0 && (
              <ul aria-label="Files to upload" className="divide-y divide-line rounded-xl border border-line">
                {queue.map((item) => (
                  <li key={item.id} className="flex items-center gap-3 py-2.5 pl-4 pr-2">
                    <span className="flex w-11 flex-shrink-0 justify-center text-sm font-bold uppercase text-ink-mute" aria-hidden="true">
                      {item.status === 'uploading' ? <Spinner /> : item.status === 'done' ? <Icon name="check" className="h-5 w-5 text-done-600" weight={2.4} />
                        : item.status === 'error' ? <Icon name="warning" className="h-5 w-5 text-danger-600" /> : fileExt(item.file.name)}
                    </span>
                    <div className="min-w-0 flex-1">
                      {item.status === 'ready' && !uploading
                        ? <input type="text" value={item.title} maxLength={255} onChange={(e) => patch(item.id, { title: e.target.value })} aria-label={`Title for ${item.file.name}`}
                            className="w-full rounded border-b border-line bg-transparent py-0.5 font-semibold hover:border-ink-mute" />
                        : <p className="truncate font-semibold">{item.title || item.file.name}</p>}
                      <p className={`mt-0.5 text-sm ${item.status === 'error' ? 'font-medium text-danger-700' : item.duplicate ? 'text-brass-700' : 'truncate text-ink-mute'}`}>
                        {item.status === 'error' ? item.error : item.status === 'uploading' ? 'Uploading and reading the text' : item.status === 'done' ? 'Added'
                          : item.duplicate ? 'You already have this one. Uploading adds a second copy.' : `${item.file.name}, ${Math.max(1, Math.round(item.file.size / 1024))} KB`}
                      </p>
                    </div>
                    {!uploading && (
                      <button type="button" onClick={() => setQueue((p) => p.filter((q) => q.id !== item.id))} aria-label={`Remove ${item.file.name}`}
                        className="flex h-10 w-10 flex-shrink-0 items-center justify-center rounded-lg text-ink-mute hover:bg-mist hover:text-ink">
                        <Icon name="close" className="h-4 w-4" weight={2} />
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )}

            {queue.length > 0 && (
              <>
                <AudiencePicker id="kb-who-upload" value={who} onChange={setWho} knownTeams={knownTeams} disabled={uploading} />
                <Button busy={uploading} disabled={!isComplete(who) || readyCount === 0} onClick={upload}>{uploading ? 'Uploading' : `Upload ${count(readyCount)}`}</Button>
              </>
            )}
          </div>
        )}
      </section>

      <section aria-labelledby="docs-h">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <h2 id="docs-h" className="heading text-xl">{docs?.length ? count(docs.length) : 'Documents'}</h2>
          {(docs?.length ?? 0) > 5 && <div className="w-full sm:w-72"><SearchBox label="Find a document" value={find} onChange={setFind} placeholder="Find a document" /></div>}
        </div>
        {!docs ? (
          loadError ? <Notice tone="error" action={<Button variant="secondary" small onClick={load}>Try again</Button>}>{loadError}</Notice> : <Loading rows={3} />
        ) : docs.length === 0 ? (
          <Empty icon="book" title="No documents yet">Add your policies and guides. NeuraDesk answers questions only from what is here.</Empty>
        ) : shown.length === 0 ? (
          <Empty icon="search" title={`Nothing matches “${find.trim()}”`} action={<Button variant="secondary" onClick={() => setFind('')}>Show all documents</Button>} />
        ) : (
          <ul className="panel divide-y divide-line overflow-hidden">
            {shown.map((d) => {
              const open = editing?.id === d.id
              return (
                <li key={d.id} className="px-5 py-5 sm:px-6">
                  <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
                    <div className="min-w-0 flex-1 basis-72">
                      <h3 className="break-words font-semibold">{d.title}</h3>
                      <p className="mt-0.5 line-clamp-2 max-w-[75ch] break-words text-sm text-ink-mute">{d.content.slice(0, 260)}</p>
                      <p className="mt-2 flex flex-wrap gap-x-5 gap-y-0.5 text-sm text-ink-mute">
                        <span className="inline-flex items-center gap-1.5 font-semibold text-ink-soft"><Icon name={d.audience === 'everyone' ? 'people' : 'lock'} className="h-4 w-4" />{audienceLabel(d)}</span>
                        {d.file_name && <span className="break-all">{d.file_name}</span>}
                        <span>Added {relativeTime(d.created_at)}</span>
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Button variant="secondary" small aria-expanded={open} aria-label={`Change access to ${d.title}`}
                        onClick={() => setEditing(open ? null : { id: d.id, who: { audience: d.audience, teams: d.teams } })}>Change access</Button>
                      <ConfirmButton label="Delete" ariaLabel={`Delete ${d.title}`} question="Delete this document?" confirmLabel="Delete" busy={deleting === d.id} onConfirm={() => remove(d.id)} />
                    </div>
                  </div>
                  {d.security_warning && <div className="mt-4"><Notice tone="you">{d.security_warning}</Notice></div>}
                  {open && (
                    <div className="reveal mt-4 space-y-4 rounded-xl bg-mist p-4">
                      <AudiencePicker id={`who-${d.id}`} value={editing.who} knownTeams={knownTeams} disabled={savingWho} onChange={(w) => setEditing({ id: d.id, who: w })} />
                      <div className="flex gap-2">
                        <Button small busy={savingWho} disabled={!isComplete(editing.who)} onClick={saveWho}>Save access</Button>
                        <Button variant="quiet" small onClick={() => setEditing(null)}>Cancel</Button>
                      </div>
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        )}
      </section>
    </>
  )
}
