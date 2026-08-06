import { useMemo } from 'react'
import {
  DATA_TYPES,
  SEMANTIC_ROLES,
  SINGLE_VALUED_ROLES,
  type FieldMapping,
  type MappingProposal,
} from '../lib/adminApi'

/**
 * §9.2 step 3 — the mapping-review table.
 *
 * The spec calls this the highest-risk screen in Phase 3, and the reason is
 * worth stating plainly: a mis-mapped column does not fail loudly. It produces
 * a service card that is confidently, quietly wrong — "Fee: yes" instead of
 * "Fee: ₱1,200" — and nothing downstream can tell that it happened.
 *
 * So the screen is built to make the admin check the *data*, not the guess:
 *
 * * Every row shows sample values from the file next to the proposed role. The
 *   column name is what fooled the rules; the values are what expose it.
 * * Every row shows why the rule chose what it chose.
 * * Two columns claiming one single-valued role **blocks** the import. That is
 *   the exact shape of the `fee_name` / `amount_php` collision, and a warning
 *   would have been clicked through.
 * * A missing `name` role warns but does not block — a catalogue keyed on
 *   something else is unusual, not invalid.
 */
export interface MappingReviewProps {
  proposal: MappingProposal
  fields: FieldMapping[]
  onChange: (fields: FieldMapping[]) => void
  onCommit: () => void
  onCancel: () => void
  replaceExisting: boolean
  onReplaceExistingChange: (value: boolean) => void
  committing?: boolean
}

export function findBlockingConflicts(fields: FieldMapping[]): string[] {
  const conflicts: string[] = []
  for (const role of SINGLE_VALUED_ROLES) {
    const holders = fields.filter((f) => f.semantic_role === role)
    if (holders.length > 1) {
      conflicts.push(
        `${holders.map((f) => f.source_column).join(' and ')} both claim "${role}" — ` +
          'only one column may hold it.',
      )
    }
  }
  return conflicts
}

export function MappingReview({
  proposal,
  fields,
  onChange,
  onCommit,
  onCancel,
  replaceExisting,
  onReplaceExistingChange,
  committing = false,
}: MappingReviewProps) {
  const conflicts = useMemo(() => findBlockingConflicts(fields), [fields])
  const hasName = fields.some((f) => f.semantic_role === 'name')
  const unresolved = fields.filter((f) => !f.semantic_role)

  const update = (index: number, patch: Partial<FieldMapping>) => {
    onChange(fields.map((field, i) => (i === index ? { ...field, ...patch } : field)))
  }

  return (
    <section data-testid="mapping-review" className="space-y-4">
      <header>
        <h2 className="font-display text-lg text-ink">Review the mapping</h2>
        <p className="mt-1 text-base text-ink-muted">
          <span className="font-mono">{proposal.source_file}</span> — {proposal.total_rows} row
          {proposal.total_rows === 1 ? '' : 's'}. Nothing has been imported yet. Check each role
          against the sample values, not against the column name.
        </p>
      </header>

      {proposal.notes.length > 0 ? (
        <ul data-testid="proposal-notes" className="space-y-1 text-sm text-ink-muted">
          {proposal.notes.map((note, index) => (
            <li key={index}>— {note}</li>
          ))}
        </ul>
      ) : null}

      {conflicts.length > 0 ? (
        <ul
          role="alert"
          data-testid="mapping-conflicts"
          className="space-y-1 border
          border-stamp-void bg-paper p-3 text-base text-ink"
        >
          {conflicts.map((message, index) => (
            <li key={index}>{message}</li>
          ))}
        </ul>
      ) : null}

      {!hasName ? (
        <p
          role="status"
          data-testid="no-name-warning"
          className="border border-stamp-lapsed
          bg-paper p-3 text-base text-ink"
        >
          No column is mapped to <span className="font-mono">name</span>. Service cards will have no
          title. Import is still allowed.
        </p>
      ) : null}

      <div className="overflow-x-auto border border-rule bg-paper">
        <table className="w-full text-sm">
          <thead>
            <tr
              className="border-b border-rule text-left text-xs uppercase tracking-wider
              text-ink-muted"
            >
              <th className="p-2">Column</th>
              <th className="p-2">Sample values</th>
              <th className="p-2">Role</th>
              <th className="p-2">Type</th>
              <th className="p-2">Search</th>
              <th className="p-2">Why</th>
            </tr>
          </thead>
          <tbody data-testid="mapping-table">
            {fields.map((field, index) => (
              <tr
                key={field.source_column}
                data-testid={`mapping-row-${field.field_key}`}
                data-unresolved={field.semantic_role ? undefined : 'true'}
                className="border-b border-rule align-top last:border-0"
              >
                <td className="p-2">
                  <span className="font-mono text-xs text-ink">{field.source_column}</span>
                  <span className="block text-xs text-ink-muted">→ {field.field_key}</span>
                </td>
                <td className="p-2 font-mono text-xs text-ink-muted">
                  {field.samples.length ? (
                    <ul>
                      {field.samples.slice(0, 3).map((sample, i) => (
                        <li key={i} className="truncate" title={sample}>
                          {sample}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <span>(empty)</span>
                  )}
                </td>
                <td className="p-2">
                  <select
                    aria-label={`Role for ${field.source_column}`}
                    value={field.semantic_role ?? ''}
                    onChange={(event) =>
                      update(index, {
                        semantic_role: event.target.value || null,
                      })
                    }
                    className="w-full border border-rule bg-paper px-1.5 py-1 text-sm"
                  >
                    <option value="">none</option>
                    {SEMANTIC_ROLES.map((role) => (
                      <option key={role} value={role}>
                        {role}
                      </option>
                    ))}
                  </select>
                </td>
                <td className="p-2">
                  <select
                    aria-label={`Type for ${field.source_column}`}
                    value={field.data_type}
                    onChange={(event) =>
                      update(index, {
                        data_type: event.target.value as FieldMapping['data_type'],
                      })
                    }
                    className="w-full border border-rule bg-paper px-1.5 py-1 text-sm"
                  >
                    {DATA_TYPES.map((type) => (
                      <option key={type} value={type}>
                        {type}
                      </option>
                    ))}
                  </select>
                </td>
                <td className="p-2 text-center">
                  <input
                    type="checkbox"
                    aria-label={`Searchable: ${field.source_column}`}
                    checked={field.searchable}
                    onChange={(event) => update(index, { searchable: event.target.checked })}
                  />
                </td>
                <td className="p-2 text-xs text-ink-muted">
                  {field.rationale || '—'}
                  {field.needs_llm ? (
                    <span className="block text-stamp-lapsed">the rules could not decide</span>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {unresolved.length > 0 ? (
        <p className="text-sm text-ink-muted">
          {unresolved.length} column(s) are unmapped. That is safe — they are stored and shown on
          the card, but nothing searches or filters on them.
        </p>
      ) : null}

      <details className="border border-rule bg-paper">
        <summary className="cursor-pointer p-3 text-base text-ink">
          Preview the first {proposal.preview.length} row(s) as they will be stored
        </summary>
        <div className="overflow-x-auto border-t border-rule">
          <table className="w-full font-mono text-xs" data-testid="mapping-preview">
            <thead>
              <tr className="border-b border-rule text-left text-ink-muted">
                {fields.map((field) => (
                  <th key={field.field_key} className="px-2 py-1">
                    {field.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {proposal.preview.map((row, index) => (
                <tr key={index} className="border-b border-rule last:border-0">
                  {fields.map((field) => (
                    <td key={field.field_key} className="max-w-xs truncate px-2 py-1 text-ink">
                      {row[field.field_key] ?? ''}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>

      <label className="flex items-center gap-2 text-sm text-ink">
        <input
          type="checkbox"
          checked={replaceExisting}
          onChange={(event) => onReplaceExistingChange(event.target.checked)}
        />
        Replace any earlier import named “{proposal.name}” (the old one is deactivated, not deleted)
      </label>

      <div className="flex gap-2">
        <button
          type="button"
          onClick={onCommit}
          disabled={conflicts.length > 0 || committing}
          className="bg-registry px-4 py-2 text-base text-paper disabled:opacity-50"
        >
          {committing ? 'Importing…' : `Import ${proposal.total_rows} row(s)`}
        </button>
        <button type="button" onClick={onCancel} className="px-4 py-2 text-base text-ink-muted">
          Cancel
        </button>
      </div>
    </section>
  )
}
