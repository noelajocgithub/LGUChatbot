import { StatusBadge } from './StatusBadge'
import type { Source } from '../lib/api'

/**
 * §9.4: "Structured data deserves structured presentation", not a paragraph.
 *
 * A catalog source is a row, not prose — so it renders as a card with the
 * requirements, fee, processing time and office each in their own slot. A
 * reader scanning for the fee should find it in the same place every time.
 */
export interface ServiceCardProps {
  source: Source
}

/** Field keys most worth showing, in the order a citizen asks about them. */
const PREFERRED_ORDER = [
  'name',
  'service_name',
  'office',
  'responsible_office',
  'fee',
  'amount',
  'halaga',
  'processing_time',
  'turnaround',
  'requirements',
  'eligibility',
  'contact',
]

function orderedEntries(data: Record<string, string>): Array<[string, string]> {
  const entries = Object.entries(data).filter(([, v]) => v !== null && String(v).trim() !== '')
  return entries.sort(([a], [b]) => {
    const ia = PREFERRED_ORDER.indexOf(a)
    const ib = PREFERRED_ORDER.indexOf(b)
    return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib)
  })
}

function humanise(key: string): string {
  return key.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
}

/** Requirements arrive as one semicolon-separated string; a list reads better. */
function splitList(value: string): string[] {
  return value
    .split(/;|\n/)
    .map((v) => v.trim())
    .filter(Boolean)
}

export function ServiceCard({ source }: ServiceCardProps) {
  const data = source.data ?? {}
  const entries = orderedEntries(data)
  const title = data.name ?? data.service_name ?? data.permit_type ?? `Service ${source.label}`

  return (
    <article data-testid={`service-card-${source.label}`} className="rule-hairline bg-paper">
      <header className="flex items-baseline justify-between border-b border-rule px-4 py-2">
        <div className="flex items-baseline gap-2">
          <span className="font-mono text-xs text-registry">{source.label}</span>
          <h4 className="font-display text-md text-ink">{title}</h4>
        </div>
        {source.valid_until ? (
          <StatusBadge status="expired" date={source.valid_until} />
        ) : (
          <StatusBadge status="active" />
        )}
      </header>

      <dl className="grid grid-cols-[10rem_1fr] gap-x-4 gap-y-2 px-4 py-3 text-sm">
        {entries
          .filter(([key]) => key !== 'name' && key !== 'service_name')
          .map(([key, value]) => {
            const items = key.includes('requirement') ? splitList(String(value)) : null
            return (
              <div key={key} className="contents">
                <dt data-testid={`field-${key}`} className="text-ink-muted">
                  {humanise(key)}
                </dt>
                <dd className="text-ink">
                  {items && items.length > 1 ? (
                    <ul className="list-disc space-y-0.5 pl-4">
                      {items.map((item) => (
                        <li key={item}>{item}</li>
                      ))}
                    </ul>
                  ) : (
                    String(value)
                  )}
                </dd>
              </div>
            )
          })}
      </dl>

      {source.dataset ? (
        <footer className="border-t border-rule px-4 py-1.5 font-mono text-xs text-ink-muted">
          {source.dataset}
        </footer>
      ) : null}
    </article>
  )
}
