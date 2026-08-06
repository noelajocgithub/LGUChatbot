import { StatusBadge } from './StatusBadge'
import type { Source } from '../lib/api'

/**
 * The signature element (§11.4). It encodes the product's thesis: *every claim
 * is traceable and time-bound.*
 *
 * A thin vertical rule runs left of the answer. Each cited source sits on it as
 * a compact stamp: monospace source ID, reference number, status mark. Hovering
 * a claim raises its stamps; hovering a stamp highlights its claims.
 *
 * A lapsed source visible on the rail is the fastest possible way for a reader
 * to distrust an answer appropriately. That is the point.
 */
export interface ProvenanceRailProps {
  sources: Source[]
  /** Labels currently highlighted, driven by claim hover. */
  activeLabels?: Set<string>
  onHoverSource?: (label: string | null) => void
  onSelectSource?: (source: Source) => void
}

export function ProvenanceRail({
  sources,
  activeLabels,
  onHoverSource,
  onSelectSource,
}: ProvenanceRailProps) {
  if (sources.length === 0) return null

  return (
    <aside data-testid="provenance-rail" aria-label="Sources" className="border-l border-rule pl-3">
      <ul className="space-y-3">
        {sources.map((source) => {
          const active = activeLabels?.has(source.label) ?? false
          return (
            <li key={source.label}>
              <button
                type="button"
                data-testid={`rail-stamp-${source.label}`}
                data-active={active}
                onMouseEnter={() => onHoverSource?.(source.label)}
                onMouseLeave={() => onHoverSource?.(null)}
                onFocus={() => onHoverSource?.(source.label)}
                onBlur={() => onHoverSource?.(null)}
                onClick={() => onSelectSource?.(source)}
                className={`w-full text-left transition-opacity duration-[120ms] ${
                  active ? 'opacity-100' : 'opacity-70 hover:opacity-100'
                }`}
              >
                <span className="block font-mono text-xs text-registry">{source.label}</span>
                {source.reference_no ? (
                  <span className="mt-0.5 block font-mono text-xs text-ink">
                    {source.reference_no}
                  </span>
                ) : null}
                {source.status ? (
                  <span className="mt-1 block">
                    <StatusBadge
                      status={source.status}
                      date={source.status === 'active' ? null : source.effective_date}
                    />
                  </span>
                ) : null}
                {source.effective_date_is_approximate ? (
                  // The caveat must survive to the rail: an approximate date is
                  // the *earliest* the ordinance could have taken effect.
                  <span
                    data-testid={`rail-approx-${source.label}`}
                    className="mt-1 block text-xs text-ink-muted"
                  >
                    effective date approximate
                  </span>
                ) : null}
              </button>
            </li>
          )
        })}
      </ul>
    </aside>
  )
}
