import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { EmptyState } from './EmptyState'
import { StageTimings, type TraceStage } from './StageTimings'
import { adminApi, type QueryRunSummary } from '../lib/adminApi'

/**
 * The query log: what was asked, what came back, and what the guard refused.
 *
 * The inspector answers "why did *this* query behave that way" for a query the
 * admin thought to type. It cannot answer "what are people actually asking, and
 * are we answering them" — and that is the question that decides which document
 * to ingest next. Nothing new is recorded to build this; `query_runs` has been
 * written on every query since Phase 1 and simply never read back.
 */

const PAGE_SIZE = 50

/** Rounded to whole seconds above 1s: nobody tunes a 28,412ms answer by the ms. */
export function formatDuration(ms: number | null): string {
  if (ms === null || Number.isNaN(ms)) return '—'
  return ms < 1000 ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(1)}s`
}

/**
 * An answered question, a refused one, and a broken one must be tellable apart
 * at a glance — that is the whole reason to list runs rather than open each.
 */
export function outcomeOf(run: QueryRunSummary): 'answered' | 'no answer' | 'partial' {
  if (run.kept_count === 0) return 'no answer'
  return run.dropped_count > 0 ? 'partial' : 'answered'
}

/**
 * Pipeline order (§4.5), which is the order the trace records and the order the
 * diagram reads in. Columns are fixed rather than derived per row so that a
 * given step is always in the same place — the whole point of a column is
 * comparing it down the page, and that breaks the moment a row shifts it.
 */
export const PIPELINE_STEPS = [
  'router',
  'vector',
  'keyword',
  'reference',
  'catalog',
  'fusion',
  'rerank',
  'assembly',
  'generate',
] as const

/** What each step does. Shown as a column tooltip, since the header is a slug. */
export const STAGE_LABEL: Record<string, string> = {
  router: 'Router — intent, filters, as-of date',
  vector: 'Vector search — pgvector HNSW',
  keyword: 'Keyword search — Postgres FTS',
  reference: 'Reference lookup — exact ordinance number',
  catalog: 'Service catalog — structured rows',
  fusion: 'Reciprocal rank fusion',
  rerank: 'Cross-encoder rerank',
  assembly: 'Context assembly — parent sections, dedupe',
  generate: 'Generation + citation guard',
}

/**
 * The canonical steps, plus any the page actually contains that are not in the
 * list — the relaxed-retry retrievers (`vector:relaxed`) among them. Appending
 * rather than discarding them means a stage can never spend time that the table
 * silently fails to account for.
 */
export function stepColumnsFor(runs: QueryRunSummary[]): string[] {
  const extra = new Set<string>()
  for (const run of runs) {
    for (const name of Object.keys(run.stage_ms ?? {})) {
      if (!(PIPELINE_STEPS as readonly string[]).includes(name)) extra.add(name)
    }
  }
  return [...PIPELINE_STEPS, ...[...extra].sort()]
}

const OUTCOME_STYLE: Record<string, string> = {
  answered: 'text-ink-muted',
  partial: 'text-stamp-lapsed',
  'no answer': 'text-stamp-void',
}

export function QueryLog() {
  const [offset, setOffset] = useState(0)
  const [openId, setOpenId] = useState<number | null>(null)

  const page = useQuery({
    queryKey: ['query-runs', offset],
    queryFn: () => adminApi.queryRuns(PAGE_SIZE, offset),
  })

  const detail = useQuery({
    queryKey: ['query-run', openId],
    queryFn: () => adminApi.queryRun(openId as number),
    enabled: openId !== null,
  })

  if (page.isPending) return <p className="text-base text-ink-muted">Loading the log…</p>
  if (page.isError)
    return (
      <p role="alert" className="text-base text-stamp-void">
        The log could not be read: {(page.error as Error).message}
      </p>
    )

  const { runs, total } = page.data
  const stepColumns = stepColumnsFor(runs)

  return (
    <div className="space-y-6">
      <div>
        <h1 className="font-display text-xl text-ink">Query log</h1>
        <p className="mt-1 text-base text-ink-muted">
          Every question put to this assistant, with the answer given and the claims the citation
          guard refused. Recorded on the server since the first query — this is a read of it, not
          new collection.
        </p>
      </div>

      {runs.length === 0 ? (
        <EmptyState
          title="No questions yet"
          body="Once someone asks something — here or in the inspector — the question, the answer
            and the reasoning between them appear here."
        />
      ) : (
        <>
          <p className="font-mono text-xs text-ink-muted">
            {total} question{total === 1 ? '' : 's'} recorded · showing {offset + 1}–
            {offset + runs.length}
          </p>

          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-base">
              <thead>
                <tr className="border-b border-rule text-left text-sm text-ink-muted">
                  <th className="py-2 pr-4 font-normal">Asked</th>
                  <th className="py-2 pr-4 font-normal">Question</th>
                  <th className="py-2 pr-4 font-normal">Outcome</th>
                  <th className="py-2 pr-4 font-normal">Model</th>
                  {stepColumns.map((step) => (
                    <th
                      key={step}
                      title={STAGE_LABEL[step] ?? step}
                      className="py-2 pr-3 text-right font-mono text-xs font-normal"
                    >
                      {step}
                    </th>
                  ))}
                  <th className="py-2 pr-2 text-right font-normal">Total</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((run) => {
                  const outcome = outcomeOf(run)
                  const measured = Object.values(run.stage_ms ?? {}).reduce((a, b) => a + b, 0)
                  return (
                    <tr key={run.id} className="border-b border-rule align-top">
                      <td className="py-2 pr-4 font-mono text-xs text-ink-muted">
                        {new Date(run.created_at).toLocaleString()}
                      </td>
                      <td className="min-w-[18rem] py-2 pr-4">
                        <button
                          type="button"
                          onClick={() => setOpenId(openId === run.id ? null : run.id)}
                          aria-expanded={openId === run.id}
                          className="text-left text-registry underline-offset-2 hover:underline"
                        >
                          {run.query}
                        </button>
                        {run.answer_preview ? (
                          <p className="mt-1 text-sm text-ink-muted">{run.answer_preview}</p>
                        ) : (
                          <p className="mt-1 text-sm text-stamp-void">No answer was returned.</p>
                        )}
                      </td>
                      <td className={`py-2 pr-4 text-sm ${OUTCOME_STYLE[outcome]}`}>
                        {outcome}
                        {run.dropped_count > 0 ? (
                          <span className="block font-mono text-xs">
                            {run.dropped_count} dropped
                          </span>
                        ) : null}
                      </td>
                      <td className="py-2 pr-4 font-mono text-xs text-ink-muted">
                        {run.chat_model ?? '—'}
                      </td>
                      {stepColumns.map((step) => {
                        const ms = run.stage_ms?.[step]
                        // Absent is not zero. A stage that never ran — the
                        // catalog on a document-only query — must not read as a
                        // stage that ran instantly.
                        if (ms === undefined) {
                          return (
                            <td
                              key={step}
                              className="py-2 pr-3 text-right font-mono text-xs text-ink-muted/40"
                            >
                              —
                            </td>
                          )
                        }
                        const share = measured > 0 ? (ms / measured) * 100 : 0
                        const dominant = step === run.slowest_stage
                        return (
                          <td
                            key={step}
                            className={`py-2 pr-3 text-right font-mono text-xs ${
                              dominant ? 'text-ink' : 'text-ink-muted'
                            }`}
                          >
                            {formatDuration(ms)}
                            <span className="block text-ink-muted/70">{share.toFixed(1)}%</span>
                          </td>
                        )
                      })}
                      <td className="py-2 pr-2 text-right font-mono text-xs text-ink">
                        {formatDuration(run.total_ms)}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          {total > PAGE_SIZE ? (
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                className="border border-rule px-3 py-1.5 text-base disabled:opacity-40"
              >
                Newer
              </button>
              <button
                type="button"
                disabled={offset + PAGE_SIZE >= total}
                onClick={() => setOffset(offset + PAGE_SIZE)}
                className="border border-rule px-3 py-1.5 text-base disabled:opacity-40"
              >
                Older
              </button>
            </div>
          ) : null}
        </>
      )}

      {openId !== null ? (
        <section data-testid="run-detail" className="border border-rule bg-paper p-4">
          {detail.isPending ? (
            <p className="text-base text-ink-muted">Loading…</p>
          ) : detail.isError ? (
            <p role="alert" className="text-base text-stamp-void">
              That run could not be loaded: {(detail.error as Error).message}
            </p>
          ) : detail.data ? (
            <RunDetail run={detail.data} onClose={() => setOpenId(null)} />
          ) : null}
        </section>
      ) : null}
    </div>
  )
}

function RunDetail({
  run,
  onClose,
}: {
  run: NonNullable<Awaited<ReturnType<typeof adminApi.queryRun>>>
  onClose: () => void
}) {
  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between">
        <h2 className="font-display text-md text-ink">{run.query}</h2>
        <button type="button" onClick={onClose} className="text-sm text-ink-muted hover:text-ink">
          Close
        </button>
      </div>

      <p className="font-mono text-xs text-ink-muted">
        run {run.id} · as of {run.as_of_date} · {run.chat_model ?? 'model not recorded'}
      </p>

      <div>
        <h3 className="text-sm text-ink-muted">Answer</h3>
        <p className="mt-1 whitespace-pre-wrap text-base text-ink">
          {run.answer || 'No answer was returned.'}
        </p>
      </div>

      {run.dropped_claims.length > 0 ? (
        <div>
          <h3 className="text-sm text-ink-muted">
            Refused by the citation guard ({run.dropped_claims.length})
          </h3>
          <ul className="mt-1 space-y-2">
            {run.dropped_claims.map((claim, index) => (
              <li key={index} className="border-l-2 border-stamp-lapsed pl-3">
                <p className="text-base text-ink">{claim.text}</p>
                <p className="font-mono text-xs text-ink-muted">
                  {claim.reason}
                  {claim.sources.length > 0 ? ` · cited ${claim.sources.join(', ')}` : ''}
                </p>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <div>
        <h3 className="text-sm text-ink-muted">Processing time by step</h3>
        <div className="mt-1">
          <StageTimings
            stages={((run.trace?.stages as TraceStage[] | undefined) ?? []) as TraceStage[]}
          />
        </div>
      </div>

      <details>
        {/* Collapsed: the trace is the inspector's job, and a wall of JSON on
            open would bury the answer, which is what the log is read for. */}
        <summary className="cursor-pointer text-sm text-ink-muted">
          Router output and full trace
        </summary>
        <pre className="mt-2 overflow-x-auto font-mono text-xs text-ink">
          {JSON.stringify({ router: run.router_output, trace: run.trace }, null, 2)}
        </pre>
      </details>
    </div>
  )
}
