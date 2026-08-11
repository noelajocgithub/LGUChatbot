import { CitationChip } from './CitationChip'
import { ServiceCard } from './ServiceCard'
import type { ChatAnswer, Source } from '../lib/api'

/**
 * An assistant turn: an elevated card, left-aligned, opposite the user's bubble
 * (DECISIONS 2026-08-07-01).
 *
 * The provenance rail is gone. It put every source in the gutter beside every
 * answer, which meant reading an answer involved mapping "S1" to a stamp by
 * eye. Its job — *a reader must see that a cited ordinance is lapsed* — now
 * lives in two better places: the citation chip itself carries the status, and
 * the sources panel lists them in full.
 */

/** Renders **bold** runs so a claim can carry a heading without a size change. */
function renderEmphasis(text: string) {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, index) =>
    part.startsWith('**') && part.endsWith('**') ? (
      <strong key={index} className="font-semibold text-ink">
        {part.slice(2, -2)}
      </strong>
    ) : (
      part
    ),
  )
}

export interface AnswerProps {
  answer: ChatAnswer
  onSelectSource?: (source: Source) => void
}

export function Answer({ answer, onSelectSource }: AnswerProps) {
  const sourceFor = (label: string) => answer.sources.find((s) => s.label === label)

  return (
    <article
      data-testid="answer"
      className="max-w-[85%] rounded-lg border border-rule bg-paper p-5 shadow-card
        transition-shadow duration-fast hover:shadow-card-hover"
    >
      {/* Service rows render as cards above the prose answer (§9.4): a citizen
          asking "how do I apply" wants the fee and requirements, not a
          paragraph that mentions them. */}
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
          className="mb-4 rounded-sm bg-stamp-lapsed-bg px-3 py-2 text-sm text-stamp-lapsed"
        >
          This answer cites at least one document that has been superseded or has expired. Check the
          status before relying on it.
        </p>
      ) : null}

      {answer.claims.length > 0 ? (
        <div className="space-y-3 text-base text-ink">
          {answer.claims.map((claim, index) => (
            <p key={index} data-testid={`claim-${index}`}>
              {renderEmphasis(claim.text)}{' '}
              {claim.sources.map((label) => (
                <CitationChip
                  key={label}
                  label={label}
                  source={sourceFor(label)}
                  onSelect={onSelectSource}
                />
              ))}
            </p>
          ))}
        </div>
      ) : (
        // The explicit no-answer, never an empty bubble (§7.8).
        <p data-testid="no-answer" className="text-base text-ink-muted">
          {answer.answer}
        </p>
      )}
    </article>
  )
}
