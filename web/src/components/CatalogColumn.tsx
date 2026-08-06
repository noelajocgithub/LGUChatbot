/**
 * §9.4 in the inspector: the catalog runs *beside* fusion, not through it.
 *
 * This is deliberately not a column inside `FusionColumn`. Adding "catalog" to
 * that table's retriever list renders a column that is empty on every row —
 * which reads as "the catalog ran and lost", the precise opposite of what
 * happens. Structured rows are selected by SQL predicates and never scored
 * against prose chunks, so they get their own section and the bypass is stated
 * in words.
 */
export interface CatalogRowSummary {
  catalog_row_id: number | null
  rank: number
  score: number
  dataset?: string | null
  data?: Record<string, string> | null
  match?: string | null
  filters_relaxed?: Record<string, unknown> | null
  preview: string
}

export interface CatalogColumnProps {
  rows: CatalogRowSummary[]
  /** Absent when the router decided the question needed no service lookup. */
  ran: boolean
  notes?: string[]
}

export function CatalogColumn({ rows, ran, notes = [] }: CatalogColumnProps) {
  if (!ran) {
    return (
      <section data-testid="catalog-column" className="border border-rule bg-paper px-4 py-3">
        <h3 className="font-display text-md text-ink">Catalog</h3>
        <p className="mt-1 text-sm text-ink-muted">
          Not consulted — the router did not classify this as a service question.
        </p>
      </section>
    )
  }

  const relaxed = rows.find((row) => row.filters_relaxed)

  return (
    <section data-testid="catalog-column" className="border border-rule bg-paper">
      <header className="flex items-baseline justify-between border-b border-rule px-4 py-2">
        <h3 className="font-display text-md text-ink">Catalog</h3>
        <span data-testid="catalog-bypass-note" className="font-mono text-xs text-ink-muted">
          bypasses fusion and rerank (§9.4)
        </span>
      </header>

      {relaxed ? (
        <p
          role="status"
          data-testid="catalog-relaxed"
          className="border-b border-rule px-4 py-2
          text-sm text-stamp-lapsed"
        >
          The router’s structured filter matched nothing and was dropped:{' '}
          <span className="font-mono">{JSON.stringify(relaxed.filters_relaxed)}</span>
        </p>
      ) : null}

      {rows.length === 0 ? (
        <p className="px-4 py-3 text-sm text-ink-muted">
          Ran, and matched no service row.
          {notes.length ? ` ${notes.join('; ')}` : ''}
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full font-mono text-xs">
            <thead>
              <tr className="border-b border-rule text-left text-ink-muted">
                <th className="px-3 py-1.5">#</th>
                <th className="px-3 py-1.5">Service</th>
                <th className="px-3 py-1.5">Dataset</th>
                <th className="px-3 py-1.5">Match</th>
                <th className="px-3 py-1.5 text-right">Score</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr
                  key={row.catalog_row_id ?? row.rank}
                  data-testid={`catalog-row-${row.catalog_row_id}`}
                  className="border-b border-rule last:border-0"
                >
                  <td className="px-3 py-1 text-ink-muted">C{row.rank}</td>
                  <td className="max-w-md truncate px-3 py-1 text-ink" title={row.preview}>
                    {row.data?.service_name ?? row.data?.name ?? row.preview}
                  </td>
                  <td className="px-3 py-1 text-ink-muted">{row.dataset ?? '—'}</td>
                  <td className="px-3 py-1 text-ink-muted">{row.match ?? '—'}</td>
                  <td className="px-3 py-1 text-right text-ink-muted">{row.score.toFixed(4)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
