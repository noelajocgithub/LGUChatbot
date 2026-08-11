import { useId, useState } from 'react'
import { StatusBadge } from './StatusBadge'
import type { Source } from '../lib/api'

/**
 * An inline `[S1]` citation with a hover tooltip (DECISIONS 2026-08-07-01).
 *
 * This replaces the provenance rail. The rail showed every source beside every
 * answer, which meant the reader had to map "S1" to a stamp by eye. Attaching
 * the detail to the citation itself puts it where the question is asked.
 *
 * Three things this is careful about:
 *
 * **Focus, not just hover.** A tooltip that only opens on mouseover is
 * invisible to a keyboard user. It opens on focus too, and closes on Escape.
 *
 * **`aria-describedby`, not `title`.** The native tooltip is slow, unstyleable
 * and announced inconsistently; this is a real popover with a described-by
 * relationship so assistive technology reads it as the citation's description.
 *
 * **Status stays visible.** The whole reason the rail existed was so a reader
 * could see at a glance that a cited ordinance is superseded. That survives:
 * a lapsed source marks the chip itself, so it is legible without hovering.
 */

export interface CitationChipProps {
  label: string
  source?: Source
  onSelect?: (source: Source) => void
}

export function CitationChip({ label, source, onSelect }: CitationChipProps) {
  const [open, setOpen] = useState(false)
  const tooltipId = useId()

  const lapsed = source?.status
    ? ['superseded', 'expired', 'repealed'].includes(source.status)
    : false

  return (
    <span className="relative inline-block">
      <button
        type="button"
        data-testid={`citation-${label}`}
        data-lapsed={lapsed || undefined}
        aria-describedby={open && source ? tooltipId : undefined}
        onMouseEnter={() => setOpen(true)}
        onMouseLeave={() => setOpen(false)}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={(event) => event.key === 'Escape' && setOpen(false)}
        onClick={() => source && onSelect?.(source)}
        className={`mx-0.5 inline-flex items-center rounded-sm px-1.5 py-0.5 align-baseline
          font-mono text-xs transition-colors duration-fast
          ${
            lapsed
              ? 'bg-stamp-lapsed-bg text-stamp-lapsed hover:bg-stamp-lapsed hover:text-paper'
              : 'bg-registry-tint text-registry hover:bg-registry hover:text-paper'
          }`}
      >
        {label}
      </button>

      {open && source ? (
        <span
          role="tooltip"
          id={tooltipId}
          data-testid={`citation-tooltip-${label}`}
          className="absolute bottom-full left-1/2 z-30 mb-2 w-72 -translate-x-1/2
            animate-fade-in rounded-md border border-rule bg-paper p-3 text-left
            shadow-tooltip"
        >
          <span className="flex items-center justify-between gap-2">
            <span className="font-mono text-xs text-ink-muted">
              {source.reference_no ? `Ordinance No. ${source.reference_no}` : label}
            </span>
            {source.status ? <StatusBadge status={source.status} /> : null}
          </span>
          {source.title ? (
            <span className="mt-1.5 block text-sm leading-snug text-ink">{source.title}</span>
          ) : null}
          {source.heading_path ? (
            <span className="mt-1 block font-mono text-xs text-ink-subtle">
              {source.heading_path}
            </span>
          ) : null}
          {source.effective_date ? (
            <span className="mt-1 block text-xs text-ink-muted">
              Effective {source.effective_date}
              {source.effective_date_is_approximate ? ' or later — date not stated' : ''}
            </span>
          ) : null}
        </span>
      ) : null}
    </span>
  )
}
