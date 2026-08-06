/**
 * The 409 state (§2.6). Ingestion and chat never run concurrently, so a chat
 * request during an ingest is answered with 409 — a real product state, not an
 * error, and it must not be rendered as one.
 */
export interface IndexingBannerProps {
  progress?: number | null
  filename?: string | null
}

export function IndexingBanner({ progress, filename }: IndexingBannerProps) {
  const pct = typeof progress === 'number' ? Math.round(progress * 100) : null
  return (
    <div
      role="status"
      data-testid="indexing-banner"
      className="rule-hairline bg-registry-tint px-4 py-3 text-base text-ink"
    >
      <p>Indexing in progress — chat resumes when it finishes.</p>
      {filename ? <p className="mt-1 font-mono text-xs text-ink-muted">{filename}</p> : null}
      {pct !== null ? (
        <p className="mt-1 font-mono text-xs text-ink-muted">{pct}% complete</p>
      ) : null}
    </div>
  )
}
