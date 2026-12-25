import { useCallback, useEffect, useRef, useState } from 'react'
import type { Notify } from '../../App'
import { api } from '../../lib/api'
import { relativeTime } from '../../lib/time'
import { Button, Empty, Loading, Notice, Pager } from '../ui'
import ArticleForm from './ArticleForm'

interface Gap { ticket_id: string; question: string; desk: 'it' | 'hr'; asked_by: string; created_at: string; unhelpful: boolean; reply: string | null }

const LIMIT = 20

/** Questions the documents didn't answer: write the answer once, and NeuraDesk knows it. */
export default function Questions({ token, knownTeams, version, onToast, onChanged }: {
  token: string; knownTeams: string[]; version: number; onToast: Notify; onChanged: () => void
}) {
  const [gaps, setGaps] = useState<Gap[] | null>(null)
  const [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [writing, setWriting] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const isWriting = useRef(false)
  isWriting.current = writing !== null

  const load = useCallback(async (at: number) => {
    const r = await api<{ gaps: Gap[]; total: number }>(`/admin/kb/gaps?limit=${LIMIT}&offset=${at}`, token, { fallback: 'The questions could not be loaded.' })
    if (!r.ok) { setError(r.error); return }
    if (!r.data.gaps.length && at > 0) { load(Math.max(0, at - LIMIT)); return }
    setError(null)
    setGaps(r.data.gaps)
    setTotal(r.data.total)
    setOffset(at)
  }, [token])
  useEffect(() => { load(0) }, [load])
  // New ones appear by themselves, but never while an article is being written.
  useEffect(() => { if (version && !isWriting.current) load(offset) }, [version]) // eslint-disable-line react-hooks/exhaustive-deps

  function done() {
    setWriting(null)
    load(offset)
    onChanged()
  }

  async function dismiss(id: string) {
    setBusy(id)
    const r = await api(`/admin/kb/gaps/${id}/dismiss`, token, { method: 'POST', fallback: 'The question could not be removed.' })
    setBusy(null)
    if (!r.ok) { onToast(r.error, 'error'); return }
    onToast('Removed from this list. The ticket itself is unchanged.', 'success')
    done()
  }

  if (error) return <Notice tone="error" action={<Button variant="secondary" small onClick={() => load(offset)}>Try again</Button>}>{error}</Notice>
  if (!gaps) return <Loading rows={3} />
  if (!gaps.length) return <Empty icon="check" title="No open questions">When your documents don’t answer a question, or the answer didn’t help, it appears here.</Empty>
  return (
    <>
      <ul className="panel divide-y divide-line overflow-hidden" aria-label="Unanswered questions">
        {gaps.map((g) => (
          <li key={g.ticket_id} className="px-5 py-5 sm:px-6">
            <p className="line-clamp-4 whitespace-pre-line break-words text-[17px] font-semibold leading-snug">{g.question}</p>
            <p className="mt-1 flex flex-wrap gap-x-4 gap-y-0.5 text-sm text-ink-mute">
              <span>{g.unhelpful ? 'The answer didn’t help' : 'No answer in your documents'}</span>
              <span>{g.asked_by}, {relativeTime(g.created_at)}</span>
              {g.desk === 'hr' && <span>HR</span>}
            </p>
            {g.reply && <p className="mt-3 max-w-[68ch] whitespace-pre-line break-words border-l-2 border-line pl-4 text-ink-soft">{g.reply}</p>}
            <div className="mt-4">
              {writing === g.ticket_id
                ? <ArticleForm ticketId={g.ticket_id} question={g.question} reply={g.reply ?? ''} token={token} knownTeams={knownTeams} onSaved={done} onCancel={() => setWriting(null)} onToast={onToast} />
                : (
                  <div className="flex flex-wrap gap-2">
                    <Button variant="secondary" small icon="pencil" onClick={() => setWriting(g.ticket_id)}>{g.reply ? 'Save reply as article' : 'Write the answer'}</Button>
                    <Button variant="quiet" small busy={busy === g.ticket_id} onClick={() => dismiss(g.ticket_id)}>No article needed</Button>
                  </div>
                )}
            </div>
          </li>
        ))}
      </ul>
      <Pager offset={offset} limit={LIMIT} total={total} onChange={(o) => { load(o); window.scrollTo(0, 0) }} newer="Newer" older="Older" />
    </>
  )
}
