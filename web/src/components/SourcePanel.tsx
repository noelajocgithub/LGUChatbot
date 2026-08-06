import { X } from 'lucide-react'
import { StatusBadge } from './StatusBadge'
import type { Source } from '../lib/api'

/**
 * Opened by clicking a source chip (§7.9): title, reference number, status,
 * dates, the exact section text, and the page number for PDFs.
 */
export interface SourcePanelProps {
  source: Source | null
  onClose: () => void
}

export function SourcePanel({ source, onClose }: SourcePanelProps) {
  if (!source) return null

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`Source ${source.label}`}
      data-testid="source-panel"
      className="fixed inset-y-0 right-0 z-20 w-full max-w-xl overflow-y-auto
        border-l border-rule bg-paper shadow-overlay"
    >
      <div className="flex items-start justify-between border-b border-rule px-6 py-4">
        <div>
          <span className="font-mono text-xs text-registry">{source.label}</span>
          <h2 className="mt-1 font-display text-md text-ink">
            {source.title ?? source.reference_no ?? 'Source'}
          </h2>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close source"
          className="rounded p-1 text-ink-muted hover:text-ink"
        >
          <X size={18} />
        </button>
      </div>

      <dl
        className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 border-b border-rule px-6 py-4
        text-sm"
      >
        {source.reference_no ? (
          <>
            <dt className="text-ink-muted">Reference</dt>
            <dd className="font-mono text-ink">{source.reference_no}</dd>
          </>
        ) : null}
        {source.status ? (
          <>
            <dt className="text-ink-muted">Status</dt>
            <dd>
              <StatusBadge status={source.status} />
            </dd>
          </>
        ) : null}
        {source.effective_date ? (
          <>
            <dt className="text-ink-muted">Effective</dt>
            <dd className="font-mono text-ink">
              {source.effective_date}
              {source.effective_date_is_approximate ? (
                <span className="ml-2 font-sans text-xs text-ink-muted">
                  or later — the document states an offset from publication, and the publication
                  date is not recorded
                </span>
              ) : null}
            </dd>
          </>
        ) : null}
        {source.heading_path ? (
          <>
            <dt className="text-ink-muted">Section</dt>
            <dd className="font-mono text-xs text-ink">{source.heading_path}</dd>
          </>
        ) : null}
        {source.page !== null ? (
          <>
            <dt className="text-ink-muted">Page</dt>
            <dd className="font-mono text-ink">{source.page}</dd>
          </>
        ) : null}
      </dl>

      <div className="px-6 py-4">
        <p className="whitespace-pre-wrap text-base leading-relaxed text-ink">{source.text}</p>
      </div>
    </div>
  )
}
