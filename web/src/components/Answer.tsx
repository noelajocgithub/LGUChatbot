import { useState } from 'react'
import { ProvenanceRail } from './ProvenanceRail'
import { ServiceCard } from './ServiceCard'
import type { ChatAnswer, Source } from '../lib/api'

/**
 * An assistant turn: full-width answer with the provenance rail in the left
 * gutter (§11.3). Hovering a claim raises its stamps; hovering a stamp
 * highlights its claims — the link runs both ways (§11.4).
 */
export interface AnswerProps {
  answer: ChatAnswer
  onSelectSource?: (source: Source) => void
}

export function Answer({ answer, onSelectSource }: AnswerProps) {
  const [hoveredClaim, setHoveredClaim] = useState<number | null>(null)
  const [hoveredLabel, setHoveredLabel] = useState<string | null>(null)

  const activeLabels = new Set(
    hoveredClaim !== null ? (answer.claims[hoveredClaim]?.sources ?? []) : [],
  )

  const claimIsActive = (claim: { sources: string[] }) =>
    hoveredLabel !== null && claim.sources.includes(hoveredLabel)

  return (
    <article data-testid="answer" className="grid gap-4 md:grid-cols-[theme(spacing.rail)_1fr]">
      <div className="order-2 md:order-1">
        <ProvenanceRail
          sources={answer.sources.filter((s) => s.source_kind !== 'catalog')}
          activeLabels={activeLabels}
          onHoverSource={setHoveredLabel}
          onSelectSource={onSelectSource}
        />
      </div>

      <div className="order-1 md:order-2">
        {/* Service rows render as cards above the prose answer (§9.4): a
            citizen asking "how do I apply" wants the fee and requirements,
            not a paragraph that mentions them. */}
        {answer.sources.some((s) => s.source_kind === 'catalog') ? (
          <div data-testid="service-cards" className="mb-4 space-y-3">
            {answer.sources
              .filter((s) => s.source_kind === 'catalog')
              .map((s) => (
                <ServiceCard key={s.label} source={s} />
              ))}
          </div>
        ) : null}

        {answer.has_lapsed_sources ? (
          <p
            data-testid="lapsed-notice"
            className="mb-3 border-l-2 border-stamp-lapsed pl-3 text-sm text-ink-muted"
          >
            This answer cites at least one document that has been superseded or has expired. Check
            the status marks before relying on it.
          </p>
        ) : null}

        {answer.claims.length > 0 ? (
          <p className="text-base leading-relaxed text-ink">
            {answer.claims.map((claim, index) => (
              <span
                key={index}
                data-testid={`claim-${index}`}
                data-active={claimIsActive(claim)}
                onMouseEnter={() => setHoveredClaim(index)}
                onMouseLeave={() => setHoveredClaim(null)}
                className={`transition-colors duration-[120ms] ${
                  claimIsActive(claim) ? 'bg-registry-tint' : ''
                }`}
              >
                {claim.text}{' '}
                {claim.sources.map((label) => (
                  <button
                    key={label}
                    type="button"
                    data-testid={`chip-${index}-${label}`}
                    onClick={() => onSelectSource?.(answer.sources.find((s) => s.label === label)!)}
                    onMouseEnter={() => setHoveredLabel(label)}
                    onMouseLeave={() => setHoveredLabel(null)}
                    className="mr-1 rounded-sm border border-rule bg-registry-tint px-1
                      font-mono text-xs text-registry"
                  >
                    {label}
                  </button>
                ))}
              </span>
            ))}
          </p>
        ) : (
          // The explicit no-answer, never an empty bubble (§7.8).
          <p data-testid="no-answer" className="text-base leading-relaxed text-ink-muted">
            {answer.answer}
          </p>
        )}
      </div>
    </article>
  )
}
