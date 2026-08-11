import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle } from 'lucide-react'
import { ApiError } from '../lib/api'
import { adminApi } from '../lib/adminApi'

/**
 * Blank the content stores so a pilot can start from a known-empty state.
 *
 * The most destructive screen in the application. Three things follow from
 * that, and none of them is decoration:
 *
 * **It shows what will go before it goes.** Counts are fetched and displayed
 * against each checkbox, so "delete all data" is a number the operator has
 * read rather than a guess.
 *
 * **The confirmation is typed, not clicked.** This matches the embedding-model
 * change — the only other action here that destroys work — rather than
 * inventing a second convention for the same class of risk.
 *
 * **It says what it keeps.** An operator about to wipe a corpus wants to know
 * the reset will not also log them out or revert their model choice.
 */

type Store = 'documents' | 'catalog' | 'query_log'

const STORES: Array<{
  key: Store
  label: string
  detail: string
  countKeys: string[]
}> = [
  {
    key: 'documents',
    label: 'Documents and their vectors',
    detail:
      'Ordinances, their sections and every chunk. The embeddings live on the chunks, so this empties the vector store too. Upload history goes with it.',
    countKeys: ['documents', 'chunks'],
  },
  {
    key: 'catalog',
    label: 'Service catalogue',
    detail: 'Every imported dataset, its column mapping and its service rows.',
    countKeys: ['catalog_datasets', 'catalog_rows'],
  },
  {
    key: 'query_log',
    label: 'Query log',
    detail:
      'Past questions and the answers given. Not uploaded data — clearing it starts the pilot with clean metrics, keeping it preserves the diagnostic history.',
    countKeys: ['query_runs'],
  },
]

export function ResetPanel() {
  const queryClient = useQueryClient()
  const preview = useQuery({ queryKey: ['reset-preview'], queryFn: adminApi.resetPreview })
  const [selected, setSelected] = useState<Record<Store, boolean>>({
    documents: false,
    catalog: false,
    query_log: false,
  })
  const [confirm, setConfirm] = useState('')

  const reset = useMutation({
    mutationFn: adminApi.reset,
    onSuccess: () => {
      setSelected({ documents: false, catalog: false, query_log: false })
      setConfirm('')
      // Every list in the admin is now stale, including this panel's counts.
      void queryClient.invalidateQueries()
    },
  })

  if (!preview.data) return <p className="text-base text-ink-muted">Loading…</p>
  const { counts, phrase } = preview.data

  const chosen = STORES.filter((store) => selected[store.key])
  const phraseMatches = confirm.trim() === phrase
  const armed = chosen.length > 0 && phraseMatches && !reset.isPending

  return (
    <div className="max-w-2xl space-y-6">
      <div>
        <h1 className="text-xl font-semibold text-ink">Reset data</h1>
        <p className="mt-1 text-base text-ink-muted">
          Empty the stores you refill by uploading, so a pilot can start from a clean slate.
        </p>
      </div>

      <div className="rounded-md border border-stamp-void/30 bg-stamp-void-bg p-4">
        <p className="flex items-start gap-2 text-sm text-stamp-void">
          <AlertTriangle size={16} className="mt-0.5 shrink-0" />
          <span>
            <strong className="font-semibold">There is no undo and no backup.</strong> Anything
            cleared here has to be re-uploaded from the original files. Check you still have them
            before continuing.
          </span>
        </p>
      </div>

      <fieldset className="space-y-3">
        <legend className="sr-only">What to clear</legend>
        {STORES.map((store) => {
          const summary = store.countKeys
            .map((key) => `${counts[key] ?? 0} ${key.replace(/_/g, ' ')}`)
            .join(' · ')
          const empty = store.countKeys.every((key) => (counts[key] ?? 0) === 0)
          return (
            <label
              key={store.key}
              className={`flex gap-3 rounded-md border p-3.5 transition-colors duration-fast ${
                selected[store.key] ? 'border-registry bg-registry-tint' : 'border-rule bg-paper'
              } ${empty ? 'opacity-50' : ''}`}
            >
              <input
                type="checkbox"
                data-testid={`reset-${store.key}`}
                checked={selected[store.key]}
                disabled={empty}
                onChange={(event) =>
                  setSelected((previous) => ({ ...previous, [store.key]: event.target.checked }))
                }
                className="mt-1"
              />
              <span className="min-w-0">
                <span className="block text-base text-ink">{store.label}</span>
                <span className="mt-0.5 block font-mono text-xs text-ink-muted">
                  {empty ? 'already empty' : summary}
                </span>
                <span className="mt-1 block text-sm text-ink-muted">{store.detail}</span>
              </span>
            </label>
          )
        })}
      </fieldset>

      <p className="text-sm text-ink-muted">
        Kept either way: model roles, tuning configuration and your admin login.
      </p>

      <div className="space-y-3 rounded-md border border-rule bg-paper p-4">
        <label className="block text-sm text-ink">
          Type <span className="font-mono text-stamp-void">{phrase}</span> to confirm
          <input
            aria-label="reset confirmation"
            data-testid="reset-confirm"
            value={confirm}
            onChange={(event) => setConfirm(event.target.value)}
            className="mt-1.5 w-full rounded-sm border border-rule bg-paper px-3 py-2 text-base
              outline-none transition-colors duration-fast focus:border-registry"
          />
        </label>

        <button
          type="button"
          data-testid="reset-submit"
          disabled={!armed}
          onClick={() =>
            reset.mutate({
              documents: selected.documents,
              catalog: selected.catalog,
              query_log: selected.query_log,
              confirm: confirm.trim(),
            })
          }
          className="rounded-sm bg-stamp-void px-4 py-2 text-base font-medium text-paper
            transition-opacity duration-fast disabled:opacity-40"
        >
          {reset.isPending
            ? 'Deleting…'
            : chosen.length === 0
              ? 'Select what to clear'
              : `Delete ${chosen.length} store${chosen.length === 1 ? '' : 's'} permanently`}
        </button>

        {reset.isError ? (
          <p role="alert" data-testid="reset-error" className="text-sm text-stamp-void">
            {reset.error instanceof ApiError ? reset.error.message : 'The reset failed.'}
          </p>
        ) : null}

        {reset.isSuccess ? (
          <div
            role="status"
            data-testid="reset-done"
            className="animate-fade-in rounded-sm bg-stamp-active-bg p-3 text-sm text-stamp-active"
          >
            <p className="font-medium">Deleted. You can upload new data now.</p>
            <ul className="mt-1 font-mono text-xs">
              {Object.entries(reset.data.deleted).map(([key, value]) => (
                <li key={key}>
                  {value} {key.replace(/_/g, ' ')}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>
    </div>
  )
}
