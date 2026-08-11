import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { StatusBadge } from '../../components/StatusBadge'
import { FusionColumn } from '../../components/FusionColumn'
import { CatalogColumn, type CatalogRowSummary } from '../../components/CatalogColumn'
import { MappingReview } from '../../components/MappingReview'
import { LiveProgressCard, isRunning, shouldPollJobs } from '../../components/LiveProgressCard'
import { QueryLog } from '../../components/QueryLog'
import { ResetPanel } from '../../components/ResetPanel'
import { RerankInspector, type RerankRow } from '../../components/RerankInspector'
import { ApiError } from '../../lib/api'
import {
  adminApi,
  type DocumentRow,
  type JobRow,
  type FieldMapping,
  type ImportResult,
  type MappingProposal,
  type UploadResult,
} from '../../lib/adminApi'

type Tab = 'library' | 'catalog' | 'inspector' | 'logs' | 'models' | 'reset'

/**
 * What the library ingests (§7.1), in one place so the file picker, the
 * drag-and-drop filter and the on-screen label can never disagree.
 *
 * Markdown is a first-class format alongside JSON, TXT, CSV and XLSX — it goes
 * through the same parse → section → chunk → embed path.
 */
export const UPLOAD_EXTENSIONS = [
  '.json',
  '.md',
  '.markdown',
  '.txt',
  '.csv',
  '.xlsx',
  '.xlsm',
  '.pdf',
] as const

/**
 * MIME types are listed *alongside* the extensions in `accept`.
 *
 * Extensions alone are unreliable in the OS file picker: a `.md` file often
 * carries `text/markdown`, sometimes `text/x-markdown`, and frequently no type
 * at all, and some pickers grey out anything they cannot match. Offering both
 * is what makes Markdown selectable everywhere rather than only on machines
 * that happen to know the extension.
 */
const UPLOAD_ACCEPT = [
  ...UPLOAD_EXTENSIONS,
  'text/markdown',
  'text/x-markdown',
  'text/plain',
  'application/json',
  'text/csv',
  'application/pdf',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
].join(',')

/** Extension test, since a dropped file's `type` is often empty or wrong. */
export function isSupportedUpload(name: string): boolean {
  const lower = name.toLowerCase()
  return UPLOAD_EXTENSIONS.some((extension) => lower.endsWith(extension))
}

/** §7.10. Server-guarded; these route checks are convenience only. */
export function AdminShell() {
  const navigate = useNavigate()
  const [tab, setTab] = useState<Tab>('library')
  const who = useQuery({
    queryKey: ['whoami'],
    queryFn: adminApi.whoami,
    retry: false,
  })

  useEffect(() => {
    if (who.isError) navigate('/admin/login', { replace: true })
  }, [who.isError, navigate])

  if (who.isPending) return <p className="p-8 text-base text-ink-muted">Checking session…</p>
  if (!who.data) return null

  return (
    <div className="flex min-h-screen bg-page">
      <nav className="w-nav border-r border-rule bg-paper p-4">
        <p className="font-display text-md text-ink">{who.data.lgu_name}</p>
        <p className="mt-1 text-sm text-ink-muted">Administration</p>
        <ul className="mt-6 space-y-1">
          {(['library', 'catalog', 'inspector', 'logs', 'models', 'reset'] as Tab[]).map((name) => (
            <li key={name}>
              <button
                type="button"
                onClick={() => setTab(name)}
                data-testid={`nav-${name}`}
                aria-current={tab === name}
                className={`w-full rounded px-2 py-1.5 text-left text-base capitalize ${
                  tab === name
                    ? name === 'reset'
                      ? 'bg-stamp-void-bg text-stamp-void'
                      : 'bg-registry-tint text-registry'
                    : name === 'reset'
                      ? 'text-stamp-void/70'
                      : 'text-ink-muted'
                }`}
              >
                {name}
              </button>
            </li>
          ))}
        </ul>
      </nav>

      <main className="mx-auto w-full max-w-admin p-8">
        {tab === 'library' ? <LibraryPanel /> : null}
        {tab === 'catalog' ? <CatalogPanel /> : null}
        {tab === 'inspector' ? <InspectorPanel /> : null}
        {tab === 'logs' ? <QueryLog /> : null}
        {tab === 'models' ? <ModelsPanel /> : null}
        {tab === 'reset' ? <ResetPanel /> : null}
      </main>
    </div>
  )
}

// --------------------------------------------------------------------------- //

function LibraryPanel() {
  const queryClient = useQueryClient()
  const documents = useQuery({
    queryKey: ['documents'],
    queryFn: adminApi.documents,
  })
  const [results, setResults] = useState<UploadResult[]>([])
  const [onlyReview, setOnlyReview] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [rejected, setRejected] = useState<string[]>([])

  const upload = useMutation({
    mutationFn: adminApi.upload,
    onMutate: () => {
      // Kick the job list immediately. Waiting for the poll's first tick means
      // the card appears a second late on a job that may only last a few.
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
    onSuccess: (uploaded) => {
      setResults(uploaded)
      void queryClient.invalidateQueries({ queryKey: ['documents'] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
    onSettled: () => {
      // One last read after the request returns, so the card lands on its
      // terminal state instead of freezing at whatever the last poll saw.
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
  })

  const jobs = useQuery({
    queryKey: ['jobs'],
    queryFn: adminApi.jobs,
    // Polls while the upload request is in flight **or** while a job row still
    // says it is running.
    //
    // The upload condition is the load-bearing one. Keying only off the data
    // was a chicken-and-egg bug: at the moment an upload starts, the cached
    // list contains no running job, so polling never began, so the running job
    // was never seen — the card sat on "Starting…" for the whole ingest and
    // then jumped to done.
    refetchInterval: (query) =>
      shouldPollJobs(upload.isPending, (query.state.data ?? []) as JobRow[]) ? 700 : false,
  })

  const remove = useMutation({
    mutationFn: adminApi.deleteDocument,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['documents'] }),
  })

  /**
   * Shared by the picker and the drop handler.
   *
   * Unsupported files are named rather than silently dropped: a file that
   * vanishes on drop is indistinguishable from an upload that failed, which is
   * how "I cannot upload .md files" gets reported about a system that ingests
   * them perfectly well.
   */
  function accept(files: File[]) {
    setRejected([])
    const supported = files.filter((file) => isSupportedUpload(file.name))
    const unsupported = files.filter((file) => !isSupportedUpload(file.name))
    if (unsupported.length) setRejected(unsupported.map((file) => file.name))
    if (supported.length) upload.mutate(supported)
  }

  // Newest first, so a fresh upload's card is the one on screen.
  const live = (jobs.data ?? []).filter(isRunning).slice(0, 3)
  const needsReview = (jobs.data ?? []).filter((j) => j.state === 'needs_review')
  // The needs-review filter becomes the default view when the queue is
  // non-empty (§7.10a).
  useEffect(() => {
    if (needsReview.length > 0) setOnlyReview(true)
  }, [needsReview.length])

  const reviewIds = new Set(needsReview.map((j) => j.document_id))
  const rows = (documents.data ?? []).filter((d: DocumentRow) => !onlyReview || reviewIds.has(d.id))

  return (
    <div className="space-y-6">
      <h1 className="font-display text-xl text-ink">Library</h1>

      {/* The label promised "Drop files here" while implementing no drop
          handler at all, so a dragged file did nothing — or navigated the
          browser away from the app. Now it is real. */}
      <label
        data-testid="dropzone"
        data-dragging={dragging || undefined}
        onDragOver={(event) => {
          event.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault()
          setDragging(false)
          accept(Array.from(event.dataTransfer?.files ?? []))
        }}
        className={`block cursor-pointer rounded-md border border-dashed p-8 text-center
          text-base transition-colors duration-fast ${
            dragging
              ? 'border-registry bg-registry-tint text-registry'
              : 'border-rule bg-paper text-ink-muted'
          }`}
      >
        <input
          type="file"
          multiple
          className="sr-only"
          aria-label="Upload documents"
          accept={UPLOAD_ACCEPT}
          onChange={(event) => {
            accept(Array.from(event.target.files ?? []))
            // Reset, so re-picking the same file after a failure still fires.
            event.target.value = ''
          }}
        />
        {upload.isPending
          ? 'Indexing…'
          : dragging
            ? 'Release to upload'
            : 'Drop files here, or click to choose. JSON, Markdown (.md), TXT, CSV, XLSX and PDF.'}
      </label>

      {live.length > 0 || upload.isPending ? (
        <div data-testid="live-progress-list" className="space-y-3">
          {live.map((job) => (
            <LiveProgressCard key={job.id} job={job} />
          ))}
          {live.length === 0 && upload.isPending ? (
            // The upload POST has been sent but no job row exists yet. Saying
            // nothing here would look like the click did nothing.
            <p className="text-sm text-ink-muted">Starting…</p>
          ) : null}
        </div>
      ) : null}

      {rejected.length > 0 ? (
        <p role="alert" data-testid="rejected-files" className="text-sm text-stamp-void">
          Not uploaded — unsupported file type: {rejected.join(', ')}. Accepted:{' '}
          {UPLOAD_EXTENSIONS.join(', ')}.
        </p>
      ) : null}

      {upload.isError ? (
        <p role="alert" className="text-base text-stamp-void">
          {upload.error instanceof ApiError ? upload.error.message : 'Upload failed'}
        </p>
      ) : null}

      {results.length > 0 ? (
        <ul data-testid="upload-results" className="space-y-1 text-sm">
          {results.map((result) => (
            <li key={result.filename} className="font-mono">
              <span className={result.ok ? 'text-stamp-active' : 'text-stamp-void'}>
                {result.ok ? 'indexed' : 'failed'}
              </span>{' '}
              {result.filename}
              {result.ok ? (
                <span className="text-ink-muted">
                  {' '}
                  — {result.sections} sections, {result.chunks} chunks
                  {result.demoted.length ? `, superseded ${result.demoted.length} document(s)` : ''}
                </span>
              ) : (
                <span className="text-ink-muted"> — {result.error}</span>
              )}
            </li>
          ))}
        </ul>
      ) : null}

      {needsReview.length > 0 ? (
        <label className="flex items-center gap-2 text-sm text-ink">
          <input
            type="checkbox"
            checked={onlyReview}
            onChange={(event) => setOnlyReview(event.target.checked)}
          />
          Needs review only ({needsReview.length})
        </label>
      ) : null}

      <table className="w-full border border-rule bg-paper text-sm">
        <thead>
          <tr
            className="border-b border-rule text-left text-xs uppercase tracking-wider
            text-ink-muted"
          >
            <th className="p-2">Title</th>
            <th className="p-2">Reference</th>
            <th className="p-2">Type</th>
            <th className="p-2">Status</th>
            <th className="p-2">Effective</th>
            <th className="p-2 text-right">Chunks</th>
            <th className="p-2" />
          </tr>
        </thead>
        <tbody data-testid="library-table">
          {rows.map((doc) => (
            <tr key={doc.id} className="border-b border-rule last:border-0">
              <td className="p-2 text-ink">{doc.title}</td>
              <td className="p-2 font-mono text-xs">{doc.reference_no ?? '—'}</td>
              <td className="p-2 text-ink-muted">{doc.doc_type}</td>
              <td className="p-2">
                <StatusBadge status={doc.status} />
              </td>
              <td className="p-2 font-mono text-xs">
                {doc.effective_date ?? '—'}
                {doc.effective_date_is_approximate ? (
                  <span title="approximate — derived from a publication offset"> ~</span>
                ) : null}
              </td>
              <td className="p-2 text-right font-mono text-xs">{doc.chunk_count}</td>
              <td className="p-2 text-right">
                <button
                  type="button"
                  data-testid={`delete-${doc.id}`}
                  onClick={() => {
                    // Confirmation names the chunk count (§7.10a).
                    if (
                      window.confirm(
                        `Delete "${doc.title}" and its ${doc.chunk_count} chunks? ` +
                          'This cannot be undone.',
                      )
                    ) {
                      remove.mutate(doc.id)
                    }
                  }}
                  className="text-sm text-stamp-void"
                >
                  Delete
                </button>
              </td>
            </tr>
          ))}
          {rows.length === 0 ? (
            <tr>
              <td colSpan={7} className="p-6 text-center text-ink-muted">
                No documents yet. Upload files above to index them.
              </td>
            </tr>
          ) : null}
        </tbody>
      </table>
    </div>
  )
}

// --------------------------------------------------------------------------- //

/**
 * §9.2 — the two-phase catalog import.
 *
 * The file is held in component state between propose and commit because the
 * server writes nothing on propose and keeps no partial import; commit re-sends
 * the bytes alongside the mapping the admin approved.
 */
function CatalogPanel() {
  const queryClient = useQueryClient()
  const datasets = useQuery({
    queryKey: ['datasets'],
    queryFn: adminApi.datasets,
  })

  const [file, setFile] = useState<File | null>(null)
  const [name, setName] = useState('')
  const [proposal, setProposal] = useState<MappingProposal | null>(null)
  const [fields, setFields] = useState<FieldMapping[]>([])
  const [replaceExisting, setReplaceExisting] = useState(true)
  const [imported, setImported] = useState<ImportResult | null>(null)

  const reset = () => {
    setFile(null)
    setProposal(null)
    setFields([])
  }

  const propose = useMutation({
    mutationFn: ({ file: f, name: n }: { file: File; name: string }) =>
      adminApi.proposeCatalog(f, n),
    onSuccess: (result) => {
      setProposal(result)
      setFields(result.fields)
      setName(result.name)
      setImported(null)
    },
  })

  const commit = useMutation({
    mutationFn: () => {
      if (!file || !proposal) throw new Error('nothing to import')
      return adminApi.commitCatalog(file, {
        name,
        source_file: proposal.source_file,
        fields,
        replace_existing: replaceExisting,
      })
    },
    onSuccess: (result) => {
      setImported(result)
      reset()
      void queryClient.invalidateQueries({ queryKey: ['datasets'] })
    },
  })

  const toggle = useMutation({
    mutationFn: ({ id, active }: { id: number; active: boolean }) =>
      adminApi.setDatasetActive(id, active),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['datasets'] }),
  })

  const remove = useMutation({
    mutationFn: adminApi.deleteDataset,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['datasets'] }),
  })

  const error = propose.error ?? commit.error

  return (
    <div className="space-y-6">
      <h1 className="font-display text-xl text-ink">Service catalog</h1>
      <p className="text-base text-ink-muted">
        Spreadsheets of services and fees. Imported in two steps: you review the column mapping
        before anything is written.
      </p>

      {!proposal ? (
        <div className="space-y-3">
          <label
            data-testid="catalog-dropzone"
            className="block cursor-pointer border border-dashed border-rule bg-paper p-8
              text-center text-base text-ink-muted"
          >
            <input
              type="file"
              className="sr-only"
              aria-label="Upload a catalog file"
              accept=".csv,.xlsx,.xlsm"
              onChange={(event) => {
                const chosen = event.target.files?.[0]
                if (!chosen) return
                setFile(chosen)
                propose.mutate({ file: chosen, name })
              }}
            />
            {propose.isPending
              ? 'Reading the file…'
              : 'Choose a CSV or XLSX. Nothing is imported until you approve the mapping.'}
          </label>
          <label className="block text-sm text-ink">
            Dataset name (optional — defaults to the filename)
            <input
              value={name}
              aria-label="Dataset name"
              onChange={(event) => setName(event.target.value)}
              className="mt-1 w-full border border-rule bg-paper px-2 py-1.5 text-base"
            />
          </label>
        </div>
      ) : (
        <MappingReview
          proposal={proposal}
          fields={fields}
          onChange={setFields}
          onCommit={() => commit.mutate()}
          onCancel={reset}
          replaceExisting={replaceExisting}
          onReplaceExistingChange={setReplaceExisting}
          committing={commit.isPending}
        />
      )}

      {error ? (
        <p role="alert" className="text-base text-stamp-void">
          {error instanceof ApiError ? error.message : 'The catalog import failed'}
        </p>
      ) : null}

      {imported ? (
        <div data-testid="import-result" className="border border-stamp-active bg-paper p-3">
          <p className="text-base text-ink">
            Imported {imported.rows_imported} row(s) into “{imported.name}”.
          </p>
          <ul className="mt-1 space-y-1 text-sm text-ink-muted">
            {imported.notes.map((note, index) => (
              <li key={index}>— {note}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <table className="w-full border border-rule bg-paper text-sm">
        <thead>
          <tr
            className="border-b border-rule text-left text-xs uppercase tracking-wider
            text-ink-muted"
          >
            <th className="p-2">Dataset</th>
            <th className="p-2">Source</th>
            <th className="p-2">Roles mapped</th>
            <th className="p-2 text-right">Rows</th>
            <th className="p-2">State</th>
            <th className="p-2" />
          </tr>
        </thead>
        <tbody data-testid="dataset-table">
          {(datasets.data ?? []).map((dataset) => (
            <tr key={dataset.id} className="border-b border-rule last:border-0">
              <td className="p-2 text-ink">{dataset.name}</td>
              <td className="p-2 font-mono text-xs text-ink-muted">{dataset.source_file}</td>
              <td className="p-2 font-mono text-xs text-ink-muted">
                {dataset.fields
                  .filter((f) => f.semantic_role)
                  .map((f) => f.semantic_role)
                  .join(', ') || '—'}
              </td>
              <td className="p-2 text-right font-mono text-xs">{dataset.row_count}</td>
              <td className="p-2">
                <span className={dataset.active ? 'text-stamp-active' : 'text-ink-muted'}>
                  {dataset.active ? 'active' : 'inactive'}
                </span>
              </td>
              <td className="p-2 space-x-3 text-right">
                <button
                  type="button"
                  data-testid={`toggle-dataset-${dataset.id}`}
                  onClick={() => toggle.mutate({ id: dataset.id, active: !dataset.active })}
                  className="text-sm text-registry"
                >
                  {dataset.active ? 'Deactivate' : 'Reactivate'}
                </button>
                <button
                  type="button"
                  data-testid={`delete-dataset-${dataset.id}`}
                  onClick={() => {
                    // Deleting is the irreversible option; deactivating is not.
                    if (
                      window.confirm(
                        `Delete "${dataset.name}" and its ${dataset.row_count} row(s)? ` +
                          'Deactivating instead keeps them for audit.',
                      )
                    ) {
                      remove.mutate(dataset.id)
                    }
                  }}
                  className="text-sm text-stamp-void"
                >
                  Delete
                </button>
              </td>
            </tr>
          ))}
          {(datasets.data ?? []).length === 0 ? (
            <tr>
              <td colSpan={6} className="p-6 text-center text-ink-muted">
                No catalogs imported yet.
              </td>
            </tr>
          ) : null}
        </tbody>
      </table>
    </div>
  )
}

// --------------------------------------------------------------------------- //

function InspectorPanel() {
  const [query, setQuery] = useState('')
  const inspect = useMutation({ mutationFn: adminApi.inspect })
  // Narrow once: `trace` alone does not tell TypeScript that `result` is set.
  const result = inspect.data
  const trace = result?.trace

  const stage = (name: string) => trace?.stages.find((s) => s.stage === name)
  const rows = (name: string): RerankRow[] => (stage(name)?.output as RerankRow[]) ?? []

  return (
    <div className="space-y-6">
      <h1 className="font-display text-xl text-ink">Retrieval inspector</h1>
      <p className="text-base text-ink-muted">
        Runs a fresh query each time. For questions that were already asked, see the query log.
      </p>

      <form
        onSubmit={(event) => {
          event.preventDefault()
          if (query.trim()) inspect.mutate(query.trim())
        }}
        className="flex gap-2"
      >
        <label htmlFor="inspect-query" className="sr-only">
          Query to inspect
        </label>
        <input
          id="inspect-query"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Ask anything and watch the pipeline"
          className="flex-1 border border-rule bg-paper px-3 py-2 text-base"
        />
        <button type="submit" className="bg-registry px-4 py-2 text-base text-paper">
          Inspect
        </button>
      </form>

      {inspect.isPending ? <p className="text-base text-ink-muted">Running…</p> : null}

      {result && trace ? (
        <div className="space-y-4" data-testid="inspector-output">
          <p className="font-mono text-xs text-ink-muted">
            query {trace.query_id} · {trace.total_ms.toFixed(0)}ms total
          </p>

          <section className="border border-rule bg-paper p-4">
            <h3 className="font-display text-md text-ink">Router</h3>
            {stage('router')?.notes.some((n) => n.includes('fallback')) ? (
              <p role="alert" className="mt-1 text-sm text-stamp-lapsed">
                Router fallback fired — the model's output was unusable.
              </p>
            ) : null}
            <pre className="mt-2 overflow-x-auto font-mono text-xs text-ink">
              {JSON.stringify(stage('router')?.output, null, 2)}
            </pre>
          </section>

          {/* `catalog` is deliberately absent: it never enters fusion, so a
              column for it would be empty on every row and read as a loss. */}
          <FusionColumn
            rows={rows('fusion')}
            retrievers={trace.stages
              .map((s) => s.stage)
              .filter((name) => ['vector', 'keyword', 'reference'].includes(name))}
          />

          <CatalogColumn
            ran={stage('catalog') !== undefined}
            rows={(stage('catalog')?.output as CatalogRowSummary[]) ?? []}
            notes={stage('catalog')?.notes ?? []}
          />

          <RerankInspector
            before={rows('fusion')}
            after={rows('rerank')}
            reranker={result.reranker}
          />

          <section className="border border-rule bg-paper p-4">
            <h3 className="font-display text-md text-ink">Assembly</h3>
            <pre className="mt-2 overflow-x-auto font-mono text-xs text-ink">
              {JSON.stringify(stage('assembly')?.output, null, 2)}
            </pre>
          </section>

          <section className="border border-rule bg-paper p-4">
            <h3 className="font-display text-md text-ink">Answer</h3>
            <p className="mt-2 text-base text-ink">{result.answer}</p>
            {result.dropped_claims.length > 0 ? (
              <ul data-testid="dropped-claims" className="mt-3 space-y-1 text-sm">
                {result.dropped_claims.map((claim, index) => (
                  <li key={index} className="text-ink-muted">
                    <s>{claim.text}</s>{' '}
                    <span className="font-mono text-xs text-stamp-void">{claim.reason}</span>
                  </li>
                ))}
              </ul>
            ) : null}
          </section>

          <section className="border border-rule bg-paper p-4">
            <h3 className="font-display text-md text-ink">Latency</h3>
            <ul className="mt-2 font-mono text-xs text-ink-muted">
              {trace.stages.map((s) => (
                <li key={s.stage}>
                  {s.stage.padEnd(12)} {s.took_ms.toFixed(1)}ms
                  {s.notes.length ? ` — ${s.notes.join('; ')}` : ''}
                </li>
              ))}
            </ul>
          </section>
        </div>
      ) : null}
    </div>
  )
}

// --------------------------------------------------------------------------- //

function ModelsPanel() {
  const queryClient = useQueryClient()
  const models = useQuery({ queryKey: ['models'], queryFn: adminApi.models })
  const [confirm, setConfirm] = useState('')
  const [pendingEmbed, setPendingEmbed] = useState<string | null>(null)
  // Chat and router are *staged* rather than applied on change. Selecting from
  // a dropdown and having the running system change underneath you gives no
  // moment to check the choice and no signal that anything happened — the
  // operator asked for an explicit commit and an explicit confirmation.
  const [staged, setStaged] = useState<{ chat?: string; router?: string }>({})
  const [applied, setApplied] = useState<string | null>(null)

  const setRoles = useMutation({
    mutationFn: adminApi.setModels,
    onSuccess: (_result, variables) => {
      setPendingEmbed(null)
      setConfirm('')
      // Only clear the roles that were actually sent, so committing chat does
      // not silently discard a staged router change.
      setStaged((previous) => {
        const next = { ...previous }
        for (const role of Object.keys(variables)) delete next[role as 'chat' | 'router']
        return next
      })
      const names = (['chat', 'router'] as const)
        .filter((role) => role in variables)
        .map((role) => variables[role])
      setApplied(names.length ? `Model selected is applied — ${names.join(', ')}` : null)
      void queryClient.invalidateQueries({ queryKey: ['models'] })
    },
  })

  if (!models.data) return <p className="text-base text-ink-muted">Loading models…</p>
  const data = models.data

  // Roles no longer share a provider. Offering a hosted model for the embed
  // role would be offering something OpenRouter cannot do at all.
  const hosted = data.available.filter((m) => m.provider === 'openrouter')
  const local = data.available.filter((m) => m.provider !== 'openrouter')

  // A staged value equal to what is already applied is not a change; without
  // this, re-picking the current model would arm Commit and then "apply"
  // nothing while claiming it had.
  const stagedRoles = (['chat', 'router'] as const).filter(
    (role) => staged[role] !== undefined && staged[role] !== data[role],
  )
  const hasStagedChange = stagedRoles.length > 0

  return (
    <div className="space-y-6">
      <h1 className="font-display text-xl text-ink">Models</h1>

      {/* The two providers fail independently and for different reasons, so
          one banner saying "Ollama is down" would be wrong half the time.
          Chat and routing are hosted; embeddings are local. */}
      {data.providers && data.providers.openrouter === false ? (
        <p role="alert" className="border border-stamp-void bg-paper p-3 text-base text-ink">
          OpenRouter is unreachable. Chat and routing are unavailable until it returns — check the
          network and <code className="font-mono">OPENROUTER_API_KEY</code>.
        </p>
      ) : null}
      {data.providers && data.providers.ollama === false ? (
        <p role="alert" className="border border-stamp-void bg-paper p-3 text-base text-ink">
          Ollama is not running. Start it with <code className="font-mono">ollama serve</code>.
          Embedding — and therefore indexing and vector search — is unavailable until it is.
        </p>
      ) : null}

      <div className="grid grid-cols-2 gap-4">
        {(['chat', 'router'] as const).map((role) => {
          const selected = staged[role] ?? data[role]
          const changed = selected !== data[role]
          return (
            <label key={role} className="block">
              <span className="block text-sm capitalize text-ink-muted">{role}</span>
              <select
                aria-label={`${role} model`}
                value={selected}
                onChange={(event) => {
                  // Staged, not applied. Clear any stale confirmation so the
                  // banner can never describe a model that is no longer chosen.
                  setApplied(null)
                  setStaged((previous) => ({ ...previous, [role]: event.target.value }))
                }}
                className={`mt-1 w-full rounded-sm border bg-paper px-2 py-1.5 text-base
                  ${changed ? 'border-registry' : 'border-rule'}`}
              >
                {hosted.map((m) => (
                  <option key={m.name} value={m.name}>
                    {m.name}
                  </option>
                ))}
              </select>
              {changed ? (
                <span data-testid={`staged-${role}`} className="mt-1 block text-xs text-ink-muted">
                  Not applied yet — currently using <span className="font-mono">{data[role]}</span>
                </span>
              ) : null}
            </label>
          )
        })}
      </div>

      <div className="flex items-center gap-3">
        <button
          type="button"
          data-testid="commit-models"
          disabled={!hasStagedChange || setRoles.isPending}
          onClick={() =>
            setRoles.mutate(
              Object.fromEntries(stagedRoles.map((role) => [role, staged[role] as string])),
            )
          }
          className="rounded-sm bg-registry px-4 py-2 text-base font-medium text-paper
            transition-colors duration-fast hover:bg-registry-hover disabled:opacity-40"
        >
          {setRoles.isPending ? 'Applying…' : 'Commit'}
        </button>

        {hasStagedChange && !setRoles.isPending ? (
          <span className="text-sm text-ink-muted">
            {stagedRoles.length} unapplied change{stagedRoles.length === 1 ? '' : 's'}
          </span>
        ) : null}

        {applied && !hasStagedChange ? (
          <span
            role="status"
            data-testid="models-applied"
            className="animate-fade-in rounded-full bg-stamp-active-bg px-3 py-1 text-sm
              text-stamp-active"
          >
            {applied}
          </span>
        ) : null}

        {setRoles.isError ? (
          <span role="alert" data-testid="models-error" className="text-sm text-stamp-void">
            {setRoles.error instanceof ApiError
              ? setRoles.error.message
              : 'The model could not be applied.'}
          </span>
        ) : null}
      </div>

      <div className="border border-stamp-lapsed bg-paper p-4">
        <p className="text-base text-ink">
          Embedding model: <span className="font-mono">{data.embed}</span> ({data.embed_dim}
          -dimension)
        </p>
        <p className="mt-2 text-sm text-ink-muted">
          Changing this invalidates every stored vector. All {data.indexed_documents} indexed
          document(s) must be re-indexed before search is trustworthy again.
        </p>
        <select
          aria-label="embed model"
          value={pendingEmbed ?? data.embed}
          onChange={(event) => setPendingEmbed(event.target.value)}
          className="mt-3 w-full border border-rule bg-paper px-2 py-1.5 text-base"
        >
          {local.map((m) => (
            <option key={m.name} value={m.name}>
              {m.name} — {m.size_gb} GB
            </option>
          ))}
        </select>
        {pendingEmbed && pendingEmbed !== data.embed ? (
          <div className="mt-3 space-y-2">
            <label className="block text-sm text-ink">
              Type <span className="font-mono">re-index everything</span> to confirm
              <input
                aria-label="confirm re-index"
                value={confirm}
                onChange={(event) => setConfirm(event.target.value)}
                className="mt-1 w-full border border-rule bg-paper px-2 py-1.5 text-base"
              />
            </label>
            <button
              type="button"
              disabled={confirm !== 're-index everything'}
              onClick={() =>
                setRoles.mutate({
                  embed: pendingEmbed,
                  confirm_reindex: confirm,
                })
              }
              className="bg-stamp-void px-3 py-2 text-base text-paper disabled:opacity-50"
            >
              Change embedding model and re-index {data.indexed_documents} document(s)
            </button>
          </div>
        ) : null}
      </div>

      <section className="border border-rule bg-paper p-4">
        <h3 className="font-display text-md text-ink">Memory</h3>
        <p className="mt-2 font-mono text-xs text-ink-muted">
          reranker: {data.reranker} — {data.reranker_loaded ? 'loaded' : 'not loaded'}
        </p>
        <ul className="mt-1 font-mono text-xs text-ink-muted">
          {data.running.map((m, index) => (
            <li key={index}>{String(m.name ?? m.model)}</li>
          ))}
          {data.running.length === 0 ? <li>no models resident</li> : null}
        </ul>
      </section>
    </div>
  )
}
