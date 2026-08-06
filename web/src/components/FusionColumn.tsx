import type { RerankRow } from './RerankInspector'

/**
 * §8.3: each fused candidate's rank in each input list.
 *
 * This is the diagnostic that reveals which retriever is earning its keep. A
 * candidate found by both vector and keyword is a confident match; one found by
 * only one is where the two disagree, and that is exactly what an operator
 * tuning `rrf_weights` needs to see.
 */
export interface FusionColumnProps {
  rows: RerankRow[]
  /** Retrievers that ran, in pipeline order. */
  retrievers: string[]
}

export function FusionColumn({ rows, retrievers }: FusionColumnProps) {
  const contributing = retrievers.filter((name) =>
    rows.some((row) => row.fusion_ranks && name in row.fusion_ranks),
  )

  return (
    <section data-testid="fusion-column" className="border border-rule bg-paper">
      <header className="flex items-baseline justify-between border-b border-rule px-4 py-2">
        <h3 className="font-display text-md text-ink">Fusion</h3>
        <span className="font-mono text-xs text-ink-muted">
          {contributing.length > 1
            ? `weighted RRF over ${contributing.join(', ')}`
            : `only ${contributing[0] ?? 'none'} contributed`}
        </span>
      </header>

      <div className="overflow-x-auto">
        <table className="w-full font-mono text-xs">
          <thead>
            <tr className="border-b border-rule text-left text-ink-muted">
              <th className="px-3 py-1.5">#</th>
              <th className="px-3 py-1.5">Reference</th>
              {retrievers.map((name) => (
                <th key={name} className="px-3 py-1.5 text-right">
                  {name}
                </th>
              ))}
              <th className="px-3 py-1.5 text-right">RRF</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const ranks = row.fusion_ranks ?? {}
              const found = retrievers.filter((name) => name in ranks).length
              return (
                <tr
                  key={row.chunk_id ?? row.rank}
                  data-testid={`fusion-row-${row.chunk_id}`}
                  data-found-by={found}
                  className="border-b border-rule last:border-0"
                >
                  <td className="px-3 py-1 text-ink-muted">{row.rank}</td>
                  <td className="px-3 py-1 text-ink">{row.reference_no ?? row.chunk_id}</td>
                  {retrievers.map((name) => (
                    <td
                      key={name}
                      data-testid={`fusion-${row.chunk_id}-${name}`}
                      className={`px-3 py-1 text-right ${
                        name in ranks ? 'text-ink' : 'text-ink-muted opacity-40'
                      }`}
                    >
                      {name in ranks ? ranks[name] : '—'}
                    </td>
                  ))}
                  <td className="px-3 py-1 text-right text-ink-muted">
                    {row.fusion_score?.toFixed(5) ?? '—'}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}
