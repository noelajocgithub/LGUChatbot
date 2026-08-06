import { useEffect, useState } from 'react'
import { motion } from '../design/tokens'

/**
 * The rerank column pair (§7.10b): **the 50 in, the 8 out**, side by side with
 * connectors showing rank movement. Survivors emphasised, casualties dimmed.
 *
 * §11.5's first motion exception: rank movement animates once on load, because
 * what reranking *did* is otherwise very hard to read. Honours
 * prefers-reduced-motion via the global CSS rule.
 */
export interface RerankRow {
  chunk_id: number | null
  rank: number
  score: number | null
  fusion_score?: number | null
  rerank_score?: number | null
  reference_no?: string | null
  status?: string | null
  preview?: string
  /** This candidate's rank in each input list, keyed by retriever name. */
  fusion_ranks?: Record<string, number> | null
}

export interface RerankInspectorProps {
  before: RerankRow[]
  after: RerankRow[]
  reranker: string
}

export function RerankInspector({ before, after, reranker }: RerankInspectorProps) {
  const [entered, setEntered] = useState(false)
  useEffect(() => {
    const id = window.setTimeout(() => setEntered(true), 16)
    return () => window.clearTimeout(id)
  }, [])

  const survivors = new Map(after.map((row) => [row.chunk_id, row.rank]))
  const isNull = reranker.toLowerCase().includes('null')

  return (
    <section data-testid="rerank-inspector" className="border border-rule bg-paper">
      <header className="flex items-baseline justify-between border-b border-rule px-4 py-2">
        <h3 className="font-display text-md text-ink">Rerank</h3>
        <span
          data-testid="rerank-name"
          className={`font-mono text-xs ${isNull ? 'text-stamp-void' : 'text-ink-muted'}`}
        >
          {reranker}
        </span>
      </header>

      {isNull ? (
        <p role="alert" className="border-b border-rule px-4 py-2 text-sm text-stamp-void">
          The cross-encoder is not loaded, so results are in fusion order only. This is a fallback,
          not a valid configuration.
        </p>
      ) : null}

      <div className="grid grid-cols-2 gap-px bg-rule">
        <div className="bg-paper p-3">
          <p className="mb-2 text-xs uppercase tracking-wider text-ink-muted">
            In — {before.length}
          </p>
          <ol className="space-y-1">
            {before.map((row) => {
              const survived = survivors.has(row.chunk_id)
              const newRank = survivors.get(row.chunk_id)
              return (
                <li
                  key={`in-${row.chunk_id}-${row.rank}`}
                  data-testid={`rerank-in-${row.chunk_id}`}
                  data-survived={survived}
                  style={{ transitionDuration: `${motion.rerankRowMs}ms` }}
                  className={`flex items-baseline gap-2 font-mono text-xs transition-opacity
                    ${survived ? 'text-ink' : 'text-ink-muted opacity-40'}
                    ${entered ? 'opacity-100' : 'opacity-0'}`}
                >
                  <span className="w-6 text-right">{row.rank}</span>
                  <span className="w-24 truncate">{row.reference_no ?? row.chunk_id}</span>
                  {survived ? (
                    <span data-testid={`rerank-move-${row.chunk_id}`} className="text-registry">
                      → {newRank}
                    </span>
                  ) : null}
                </li>
              )
            })}
          </ol>
        </div>

        <div className="bg-paper p-3">
          <p className="mb-2 text-xs uppercase tracking-wider text-ink-muted">
            Out — {after.length}
          </p>
          <ol className="space-y-1">
            {after.map((row) => (
              <li
                key={`out-${row.chunk_id}`}
                data-testid={`rerank-out-${row.chunk_id}`}
                className="flex items-baseline gap-2 font-mono text-xs text-ink"
              >
                <span className="w-6 text-right">{row.rank}</span>
                <span className="w-24 truncate">{row.reference_no ?? row.chunk_id}</span>
                {/* Both scores visible: the inspector needs fusion and rerank. */}
                <span className="text-ink-muted">
                  f={row.fusion_score?.toFixed(5) ?? '—'} r=
                  {row.rerank_score?.toFixed(3) ?? '—'}
                </span>
              </li>
            ))}
          </ol>
        </div>
      </div>
    </section>
  )
}
