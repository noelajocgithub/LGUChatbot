import { useEffect, useRef } from 'react'
import { X } from 'lucide-react'
import { StatusBadge } from './StatusBadge'
import type { Source } from '../lib/api'

/**
 * "Referenced Ordinances & Sources" — a collapsible right-hand panel
 * (DECISIONS 2026-08-07-01).
 *
 * Replaces two things: the modal slide-over that opened on a citation click,
 * and the provenance rail beside each answer. One list, one place, always the
 * same place.
 *
 * Deliberately **not** a modal. `aria-modal` traps focus and dims the page, and
 * the point of this panel is to read the answer *and* its sources at once. The
 * previous version was a dialog and that was the wrong relationship.
 */

export interface SourcePanelProps {
  open: boolean
  sources: Source[]
  /** Scrolled into view and highlighted when the panel opens from a citation. */
  focusedLabel?: string | null
  onClose: () => void
}

export function SourcePanel({ open, sources, focusedLabel, onClose }: SourcePanelProps) {
  const focusedRef = useRef<HTMLLIElement | null>(null)

  useEffect(() => {
    if (!open || !focusedLabel) return
    // Optional-called: scrolling is a nicety, and an environment without it
    // (jsdom, older browsers) must still get a working panel.
    focusedRef.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
  }, [open, focusedLabel])

  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  const documents = sources.filter((s) => s.source_kind !== 'catalog')

  return (
    <aside
      data-testid="source-panel"
      data-open={open || undefined}
      aria-label="Referenced ordinances and sources"
      aria-hidden={!open}
      className={`fixed inset-y-0 right-0 z-20 flex w-source-panel max-w-full flex-col
        border-l border-rule bg-paper shadow-overlay transition-transform duration-panel
        ease-out ${open ? 'translate-x-0' : 'translate-x-full'}`}
    >
      <header className="flex items-start justify-between gap-3 border-b border-rule px-5 py-4">
        <div>
          <h2 className="text-base font-semibold text-ink">Referenced Ordinances &amp; Sources</h2>
          <p className="mt-0.5 text-xs text-ink-muted">
            {documents.length} document{documents.length === 1 ? '' : 's'} cited in this answer
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close sources"
          className="rounded-sm p-1 text-ink-muted transition-colors duration-fast
            hover:bg-page hover:text-ink"
        >
          <X size={18} />
        </button>
      </header>

      <ol className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
        {documents.map((source) => {
          const isFocused = source.label === focusedLabel
          return (
            <li
              key={source.label}
              ref={isFocused ? focusedRef : undefined}
              data-testid={`panel-source-${source.label}`}
              data-focused={isFocused || undefined}
              className={`rounded-md border p-3.5 transition-colors duration-fast ${
                isFocused ? 'border-registry bg-registry-tint' : 'border-rule bg-paper'
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono text-xs text-registry">{source.label}</span>
                {source.status ? <StatusBadge status={source.status} /> : null}
              </div>

              {source.reference_no ? (
                <p className="mt-1.5 font-mono text-xs text-ink-muted">
                  Ordinance No. {source.reference_no}
                </p>
              ) : null}

              {source.title ? (
                <h3 className="mt-1 text-sm font-medium leading-snug text-ink">{source.title}</h3>
              ) : null}

              {source.heading_path ? (
                <p className="mt-1 font-mono text-xs text-ink-subtle">{source.heading_path}</p>
              ) : null}

              {source.effective_date ? (
                <p className="mt-1 text-xs text-ink-muted">
                  Effective {source.effective_date}
                  {source.effective_date_is_approximate ? (
                    <span className="text-ink-subtle">
                      {' '}
                      or later — the document states an offset from publication, and the publication
                      date is not recorded
                    </span>
                  ) : null}
                </p>
              ) : null}

              <p
                className="mt-2.5 whitespace-pre-wrap border-t border-rule pt-2.5 text-sm
                leading-relaxed text-ink-muted"
              >
                {source.text}
              </p>
            </li>
          )
        })}

        {documents.length === 0 ? (
          <li className="text-sm text-ink-muted">No document sources were cited in this answer.</li>
        ) : null}
      </ol>
    </aside>
  )
}
