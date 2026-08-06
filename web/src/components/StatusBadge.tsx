import type { DocumentStatus } from '../lib/api'

/**
 * A registry stamp (§11.4): Plex Mono, uppercase, letter-spaced, 1px box in the
 * status colour. Reads as a rubber stamp without tilting or texturing it.
 *
 * A lapsed source visible on an answer is the fastest way for a reader to
 * distrust it appropriately, which is the point of the whole component.
 */

const STYLES: Record<DocumentStatus, string> = {
  active: 'text-stamp-active border-stamp-active',
  superseded: 'text-stamp-lapsed border-stamp-lapsed',
  expired: 'text-stamp-lapsed border-stamp-lapsed',
  repealed: 'text-stamp-void border-stamp-void',
  draft: 'text-ink-muted border-ink-muted',
  unknown: 'text-ink-muted border-ink-muted',
}

const LABELS: Record<DocumentStatus, string> = {
  active: 'ACTIVE',
  superseded: 'SUPERSEDED',
  expired: 'EXPIRED',
  repealed: 'REPEALED',
  draft: 'NOT YET IN FORCE',
  unknown: 'STATUS UNKNOWN',
}

export interface StatusBadgeProps {
  status: DocumentStatus
  /** Appended after a middot, e.g. `SUPERSEDED · 2024-06-01`. */
  date?: string | null
}

export function StatusBadge({ status, date }: StatusBadgeProps) {
  return (
    <span
      data-testid="status-badge"
      data-status={status}
      className={`inline-flex items-center border px-1.5 py-0.5 font-mono text-xs
        uppercase tracking-wider ${STYLES[status]}`}
    >
      {/* One text node, so the separator is a real space in `textContent`.
          A CSS margin looks right but reads as "SUPERSEDED·2024-06-01" when
          copied or announced by a screen reader. */}
      {date ? `${LABELS[status]} · ${date}` : LABELS[status]}
    </span>
  )
}
