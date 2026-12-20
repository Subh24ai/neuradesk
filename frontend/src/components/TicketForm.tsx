import { useEffect, useRef, useState } from 'react'
import { TEMPLATE_GROUPS, firstBlank } from '../lib/templates'
import { Button, Icon, Notice } from './ui'

interface Props {
  onSubmit: (text: string, imageB64: string | null) => void
  isSubmitting: boolean
  initialText: string
  name: string
  online: boolean
  error: string | null
}

const isMac = /Mac|iPhone|iPad/i.test(navigator.platform)
// The formats and sizes the server accepts (see TicketCreateRequest).
const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp']
const MAX_IMAGE_BYTES = 1_048_576
const MAX_CHARS = 4000

// What someone has typed survives a look at another page, until it is sent.
const DRAFT = 'nd_draft'
function readDraft(): string { try { return sessionStorage.getItem(DRAFT) ?? '' } catch { return '' } }
function saveDraft(text: string): void { try { sessionStorage.setItem(DRAFT, text) } catch { /* storage unavailable */ } }
export function clearDraft(): void { try { sessionStorage.removeItem(DRAFT) } catch { /* storage unavailable */ } }

export default function TicketForm({ onSubmit, isSubmitting, initialText, name, online, error }: Props) {
  const [text, setText] = useState(initialText || readDraft)
  const [image, setImage] = useState<{ name: string; url: string } | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)
  const textRef = useRef<HTMLTextAreaElement>(null)

  /** Put the cursor on the first blank to fill in, or at the end. */
  function focusBlank(value: string) {
    const blank = firstBlank(value)
    requestAnimationFrame(() => {
      textRef.current?.focus()
      textRef.current?.setSelectionRange(blank?.start ?? value.length, blank?.end ?? value.length)
    })
  }

  useEffect(() => {
    if (initialText) { saveDraft(initialText); focusBlank(initialText) }
  }, [initialText])

  function change(value: string) {
    setText(value)
    saveDraft(value)
    setProblem(null)
  }

  function addImage(file: File) {
    setProblem(null)
    if (!IMAGE_TYPES.includes(file.type)) { setProblem('Only PNG, JPEG, GIF and WebP pictures can be added.'); return }
    if (file.size > MAX_IMAGE_BYTES) { setProblem(`That picture is ${(file.size / MAX_IMAGE_BYTES).toFixed(1)} MB. The most is 1 MB.`); return }
    const reader = new FileReader()
    // Shown only once it is read, so a picture on screen is always sent.
    reader.onload = () => setImage({ name: file.name, url: reader.result as string })
    reader.onerror = () => setProblem('That picture could not be read. Try another one.')
    reader.readAsDataURL(file)
  }

  function trySend() {
    const value = text.trim()
    if (!value || isSubmitting) return
    if (firstBlank(value)) {
      setProblem('Replace the part in [brackets] with your own details first.')
      focusBlank(text)
      return
    }
    onSubmit(value, image ? image.url.split(',')[1] : null)
  }

  const message = problem ?? error
  return (
    <div>
      <h1 className="display text-[32px] sm:text-[44px]">What do you need{name ? `, ${name}` : ''}?</h1>
      <p className="mt-3 max-w-[56ch] text-ink-soft sm:text-lg">Describe it in your own words. Most requests are done in seconds, and the rest go to a person.</p>

      {!online && <div className="mt-6"><Notice tone="error">NeuraDesk isn’t responding right now. You can write your request, but sending it may fail.</Notice></div>}

      <form onSubmit={(e) => { e.preventDefault(); trySend() }}
        onDragOver={(e) => { e.preventDefault(); setDragging(true) }}
        onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragging(false) }}
        onDrop={(e) => { e.preventDefault(); setDragging(false); const f = e.dataTransfer.files?.[0]; if (f) addImage(f) }}
        className={`mt-7 rounded-2xl border bg-white shadow-lift transition-colors focus-within:border-brand-600 ${dragging ? 'border-brand-600 bg-brand-50' : 'border-line'}`}>
        <label htmlFor="ticket-text" className="sr-only">Describe your request</label>
        <textarea id="ticket-text" ref={textRef} rows={5} maxLength={MAX_CHARS} value={text}
          // eslint-disable-next-line jsx-a11y/no-autofocus
          autoFocus
          onChange={(e) => change(e.target.value)}
          onPaste={(e) => { const f = [...e.clipboardData.files].find((x) => x.type.startsWith('image/')); if (f) { e.preventDefault(); addImage(f) } }}
          onKeyDown={(e) => { if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); trySend() } }}
          placeholder="For example: I need access to the Finance shared drive for the Q3 audit."
          aria-describedby="ticket-help" aria-invalid={Boolean(problem)}
          className="block w-full resize-none rounded-t-2xl bg-transparent px-5 pb-3 pt-5 text-[17px] leading-relaxed outline-none placeholder:text-ink-mute sm:px-6" />

        {image && (
          <div className="px-5 pb-3 sm:px-6">
            <span className="inline-flex max-w-full items-center gap-3 rounded-lg border border-line bg-mist p-2 pr-1">
              <img src={image.url} alt="" className="h-11 w-11 rounded object-cover" />
              <span className="min-w-0 truncate text-sm font-medium">{image.name || 'Screenshot'}</span>
              <button type="button" aria-label="Remove screenshot" onClick={() => { setImage(null); textRef.current?.focus() }}
                className="flex h-11 w-11 flex-shrink-0 items-center justify-center rounded-lg text-ink-mute sm:h-9 sm:w-9 hover:bg-mist-deep hover:text-ink">
                <Icon name="close" className="h-4 w-4" weight={2} />
              </button>
            </span>
          </div>
        )}

        {message && <p role="alert" className="px-5 pb-3 text-sm font-medium text-danger-700 sm:px-6">{message}</p>}

        <div className="flex items-center gap-2 border-t border-line p-3">
          <Button variant="quiet" icon="image" onClick={() => fileRef.current?.click()} className="!px-3">
            <span><span className="hidden min-[420px]:inline">{image ? 'Change' : 'Add'} </span><span className="inline-block capitalize min-[420px]:normal-case">screenshot</span></span>
          </Button>
          <input ref={fileRef} type="file" accept={IMAGE_TYPES.join(',')} className="hidden" tabIndex={-1} aria-hidden="true"
            onChange={(e) => { const f = e.target.files?.[0]; if (f) addImage(f); e.target.value = '' }} />
          <span id="ticket-help" className="sr-only">You can also paste or drop a screenshot here.</span>
          <span className="ml-auto flex items-center gap-4">
            {text.length > MAX_CHARS - 500
              ? <span className={`text-sm ${text.length >= MAX_CHARS ? 'font-semibold text-danger-700' : 'text-ink-mute'}`}>{MAX_CHARS - text.length} left</span>
              : <span className="hidden text-sm text-ink-mute lg:inline">{isMac ? '⌘ Return' : 'Ctrl Enter'}</span>}
            <Button type="submit" busy={isSubmitting} disabled={!text.trim()}>{isSubmitting ? 'Sending' : 'Send request'}</Button>
          </span>
        </div>
      </form>

      <section className="mt-10" aria-labelledby="common-h">
        <h2 id="common-h" className="heading text-[17px]">Or start from a common request</h2>
        {TEMPLATE_GROUPS.map(({ group, items }) => (
          <div key={group} className="mt-3 flex gap-3 border-t border-line pt-3">
            <h3 className="w-8 flex-shrink-0 pt-2.5 text-sm font-semibold text-ink-mute">{group}</h3>
            <ul className="grid min-w-0 flex-1 sm:grid-cols-2">
              {items.map((t) => (
                <li key={t.label}>
                  <button type="button" onClick={() => { change(t.text); focusBlank(t.text) }}
                    className="flex min-h-[44px] w-full items-center gap-3 rounded-lg px-3 text-left font-medium text-ink-soft transition-colors hover:bg-mist-deep hover:text-ink">
                    <Icon name={t.icon} className="h-5 w-5 text-brand-600" /> {t.label}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </section>
    </div>
  )
}
