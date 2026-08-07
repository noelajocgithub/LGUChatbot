import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Answer } from '../../components/Answer'
import { EmptyState } from '../../components/EmptyState'
import { IndexingBanner } from '../../components/IndexingBanner'
import { PendingIndicator } from '../../components/PendingIndicator'
import { SourcePanel } from '../../components/SourcePanel'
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
  const [selected, setSelected] = useState<Source | null>(null)

  const lgu = health.data?.lgu_name ?? 'City of Butuan'
  // Only once status has actually loaded: telling the user nothing is indexed
  // while still checking is both wrong and briefly alarming.
  const empty = status.isSuccess && status.data.document_count === 0

  function onSubmit(event: React.FormEvent) {
    event.preventDefault()
    void ask(draft)
    setDraft('')
  }

  return (
    <div className="min-h-screen bg-page">
      <header className="border-b border-rule bg-paper">
        <div className="mx-auto flex max-w-chat items-baseline gap-2 px-4 py-4">
          <span className="font-display text-md text-ink">{lgu}</span>
          <span className="text-base text-ink-muted">{wordmark.text}</span>
        </div>
      </header>

      <main className="mx-auto max-w-chat px-4 pb-40 pt-6">
        {indexing ? (
          <div className="mb-6">
            <IndexingBanner progress={indexing.progress} filename={indexing.filename} />
          </div>
        ) : null}

        {turns.length === 0 ? (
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

        <div className="space-y-10">
          {turns.map((turn, index) => (
            <div key={index} className="space-y-4">
              <p className="ml-auto max-w-[80%] text-right text-base text-ink-muted">
                {turn.question}
              </p>
              {turn.answer ? (
                <Answer answer={turn.answer} onSelectSource={setSelected} />
              ) : (
                <p role="alert" className="text-base text-stamp-void">
                  {turn.error}
                </p>
              )}
            </div>
          ))}
        </div>
      </main>

      <div className="fixed inset-x-0 bottom-0 border-t border-rule bg-paper">
        {/* Above the composer, inside the fixed bar: the one place on the page
            that is visible at any window height and any scroll position. */}
        <PendingIndicator active={pending} steps={progress.steps} done={progress.done} />
        <form onSubmit={onSubmit} className="mx-auto flex max-w-chat gap-2 px-4 py-4">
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
            className="flex-1 border border-rule bg-paper px-3 py-2 text-base"
          />
          <button
            type="submit"
            disabled={pending || !draft.trim()}
            className="bg-registry px-4 py-2 text-base text-paper disabled:opacity-50"
          >
            Ask
          </button>
        </form>
      </div>

      <SourcePanel source={selected} onClose={() => setSelected(null)} />
    </div>
  )
}
