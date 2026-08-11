import type { DocumentStatus } from '../lib/api'

/**
 * A soft pill badge: tinted background, darker text of the same hue, fully
 * rounded (DECISIONS 2026-08-07-01).
 *
 * Replaces the outlined "registry stamp" of §11.4. The rubber-stamp look
 * carried the right meaning but read as debug output rather than product, so
 * the *form* changed and the *semantics* did not: status still has its own
 * colour, and a lapsed source is still unmissable on an answer.
 *
 * Sentence case rather than SHOUTING. All-caps at 12px is harder to read and
 * was doing the work that colour and shape now do.
 */

const STYLES: Record<DocumentStatus, string> = {
  active: 'bg-stamp-active-bg text-stamp-active',
  superseded: 'bg-stamp-lapsed-bg text-stamp-lapsed',
  expired: 'bg-stamp-lapsed-bg text-stamp-lapsed',
  repealed: 'bg-stamp-void-bg text-stamp-void',
  draft: 'bg-page text-ink-muted',
  unknown: 'bg-page text-ink-muted',
}

const LABELS: Record<DocumentStatus, string> = {
  active: 'Active',
  superseded: 'Superseded',
  expired: 'Expired',
  repealed: 'Repealed',
  draft: 'Not yet in force',
  unknown: 'Status unknown',
}

export interface StatusBadgeProps {
  status: DocumentStatus
  /** Appended after a middot, e.g. `Superseded · 2024-06-01`. */
  date?: string | null
}

export function StatusBadge({ status, date }: StatusBadgeProps) {
  return (
    <span
      data-testid="status-badge"
      data-status={status}
      className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs
        font-medium ${STYLES[status]}`}
    >
      {/* One text node, so the separator is a real space in `textContent`.
          A CSS margin looks right but reads as "Superseded·2024-06-01" when
          copied or announced by a screen reader. */}
      {date ? `${LABELS[status]} · ${date}` : LABELS[status]}
    </span>
  )
}
