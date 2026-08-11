import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { PanelRight } from 'lucide-react'
import { Answer } from '../../components/Answer'
import { EmptyState } from '../../components/EmptyState'
import { IndexingBanner } from '../../components/IndexingBanner'
import { SourcePanel } from '../../components/SourcePanel'
import { ThinkingProcess } from '../../components/ThinkingProcess'
import { api, type Source } from '../../lib/api'
import { wordmark } from '../../design/tokens'
import { useChat } from './useChat'

/**
 * The user surface. Chat only.
 *
 * No link, no route hint, no conditionally-rendered nav item, and nothing in
 * the DOM that references the administrative surface (§1, §7.9).
 * `test_user_bundle_purity` asserts that against the built bundle.
 */
export function ChatShell() {
  const health = useQuery({ queryKey: ['health'], queryFn: api.health })
  const status = useQuery({ queryKey: ['status'], queryFn: api.status })
  const { turns, pending, indexing, progress, ask } = useChat()
  const [draft, setDraft] = useState('')
  const [asked, setAsked] = useState('')
  const [panelOpen, setPanelOpen] = useState(false)
  const [focused, setFocused] = useState<Source | null>(null)

  const lgu = health.data?.lgu_name ?? 'City of Butuan'
  // Only once status has actually loaded: telling the user nothing is indexed
  // while still checking is both wrong and briefly alarming.
  const empty = status.isSuccess && status.data.document_count === 0

  // The panel always shows the most recent answer's sources. Anything else
  // lets the list and the answer on screen disagree.
  const latest = [...turns].reverse().find((turn) => turn.answer)?.answer
  const sources = latest?.sources ?? []

  function onSubmit(event: React.FormEvent) {
    event.preventDefault()
    if (!draft.trim()) return
    setAsked(draft.trim())
    void ask(draft)
    setDraft('')
  }

  function openSource(source: Source) {
    setFocused(source)
    setPanelOpen(true)
  }

  return (
    <div className="min-h-screen bg-page">
      <header className="sticky top-0 z-10 border-b border-rule bg-paper">
        <div className="mx-auto flex max-w-chat items-center justify-between gap-3 px-5 py-3.5">
          <div className="flex items-baseline gap-2">
            <span className="text-base font-semibold text-ink">{lgu}</span>
            <span className="text-sm text-ink-muted">{wordmark.text}</span>
          </div>
          {sources.length > 0 ? (
            <button
              type="button"
              onClick={() => setPanelOpen(!panelOpen)}
              aria-expanded={panelOpen}
              data-testid="toggle-sources"
              className="flex items-center gap-1.5 rounded-sm px-2 py-1 text-sm text-ink-muted
                transition-colors duration-fast hover:bg-page hover:text-ink"
            >
              <PanelRight size={16} />
              Sources
            </button>
          ) : null}
        </div>
      </header>

      <main className="mx-auto max-w-chat px-5 pb-44 pt-8">
        {indexing ? (
          <div className="mb-6">
            <IndexingBanner progress={indexing.progress} filename={indexing.filename} />
          </div>
        ) : null}

        {turns.length === 0 && !pending ? (
          empty ? (
            <EmptyState
              title="Nothing is indexed yet"
              body={`No ${lgu} documents have been added to this assistant yet, so it has
                nothing to answer from.`}
            />
          ) : (
            <EmptyState
              title="Ask about local ordinances"
              body={`Questions about ordinances, resolutions, city services and public notices
                of the ${lgu}. Answers cite the documents they come from, and say so when a
                document has been superseded or has expired.`}
            />
          )
        ) : null}

        <div className="space-y-8">
          {turns.map((turn, index) => (
            <div key={index} className="space-y-4">
              {/* Right-aligned, solid accent — the one place the accent fills a
                  shape rather than tinting one. */}
              <div className="flex justify-end">
                <p
                  data-testid={`question-${index}`}
                  className="max-w-[80%] rounded-lg bg-registry px-4 py-2.5 text-base text-paper"
                >
                  {turn.question}
                </p>
              </div>

              {turn.answer ? (
                <Answer answer={turn.answer} onSelectSource={openSource} />
              ) : (
                <p
                  role="alert"
                  className="max-w-[85%] rounded-lg bg-stamp-void-bg px-4 py-3 text-base
                    text-stamp-void"
                >
                  {turn.error}
                </p>
              )}
            </div>
          ))}

          {pending ? (
            <div className="space-y-4">
              <div className="flex justify-end">
                <p className="max-w-[80%] rounded-lg bg-registry px-4 py-2.5 text-base text-paper">
                  {asked}
                </p>
              </div>
              <ThinkingProcess active steps={progress.steps} done={progress.done} />
            </div>
          ) : null}
        </div>
      </main>

      <div className="fixed inset-x-0 bottom-0 border-t border-rule bg-paper">
        <form onSubmit={onSubmit} className="mx-auto flex max-w-chat gap-2 px-5 py-4">
          <label htmlFor="question" className="sr-only">
            Your question
          </label>
          <input
            id="question"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="Ask about an ordinance, a service or a fee"
            /* Deliberately NOT disabled while pending. A greyed-out box is
               indistinguishable from a broken one, and a ten-second wait is
               long enough that someone will want to start typing the next
               question. Only the submit is blocked, below. */
            className="flex-1 rounded-md border border-rule bg-paper px-3.5 py-2.5 text-base
              outline-none transition-colors duration-fast placeholder:text-ink-subtle
              focus:border-registry"
          />
          <button
            type="submit"
            disabled={pending || !draft.trim()}
            className="rounded-md bg-registry px-4 py-2.5 text-base font-medium text-paper
              transition-colors duration-fast hover:bg-registry-hover disabled:opacity-40"
          >
            Ask
          </button>
        </form>
      </div>

      <SourcePanel
        open={panelOpen}
        sources={sources}
        focusedLabel={focused?.label}
        onClose={() => setPanelOpen(false)}
      />
    </div>
  )
}
