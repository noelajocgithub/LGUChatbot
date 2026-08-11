/**
 * The admin API client.
 *
 * Separate from `lib/api.ts` on purpose: that module is reachable from the user
 * entry point, so any admin URL placed there ends up in a chunk every visitor
 * downloads. Only `src/admin.tsx` and its features import this file.
 */

import { ApiError, request, type DocumentStatus } from './api'

export interface DocumentRow {
  id: number
  title: string
  reference_no: string | null
  doc_type: string
  status: DocumentStatus
  effective_date: string | null
  effective_date_is_approximate: boolean
  expiry_date: string | null
  superseded_by_id: number | null
  metadata_source: string
  metadata_confidence: number | null
  chunk_count: number
  source_filename: string
  uploaded_at: string
  notes: string | null
}

export interface UploadResult {
  document_id: number | null
  job_id: number | null
  filename: string
  ok: boolean
  title: string | null
  reference_no: string | null
  status: string | null
  sections: number
  chunks: number
  needs_review: boolean
  supersedes: string[]
  demoted: number[]
  error: string | null
}

export interface JobRow {
  id: number
  filename: string
  state: string
  stage_detail: string | null
  progress: number | null
  /** Counts behind the percentage — "370 / 598 chunks". Null until known. */
  items_done: number | null
  items_total: number | null
  error: string | null
  document_id: number | null
  created_at: string
}

export interface TraceStage {
  stage: string
  took_ms: number
  input_summary: Record<string, unknown>
  output: unknown
  notes: string[]
}

export interface InspectResult {
  query_id: string
  answer: string
  trace: { query_id: string; total_ms: number; stages: TraceStage[] }
  dropped_claims: Array<{ text: string; sources: string[]; reason: string; detail: string }>
  reranker: string
  chat_model: string | null
}

export interface ModelsResult {
  available: Array<{
    name: string
    size_gb: number
    parameter_size: string | null
    capabilities: string[]
    /** 'openrouter' (chat, router) or 'ollama' (embeddings only). */
    provider: string
  }>
  embed: string
  chat: string
  router: string
  embed_dim: number
  reranker: string
  reranker_loaded: boolean
  running: Array<Record<string, unknown>>
  indexed_documents: number
  ollama_reachable: boolean
  /** Per-provider reachability, so the banner can name the one that is down. */
  providers: Record<string, boolean>
}

/** §9.2 step 3. One column, as proposed and as the admin may edit it. */
export interface FieldMapping {
  source_column: string
  field_key: string
  label: string
  data_type: 'text' | 'number' | 'date' | 'boolean' | 'money' | 'list'
  semantic_role: string | null
  searchable: boolean
  display_order: number
  rationale: string
  needs_llm: boolean
  samples: string[]
}

export interface MappingProposal {
  name: string
  source_file: string
  fields: FieldMapping[]
  preview: Array<Record<string, string>>
  total_rows: number
  notes: string[]
}

export interface ImportResult {
  dataset_id: number
  name: string
  rows_imported: number
  rows_inactive: number
  deactivated_datasets: number[]
  notes: string[]
}

export interface DatasetRow {
  id: number
  name: string
  source_file: string
  row_count: number
  active: boolean
  imported_at: string
  fields: FieldMapping[]
}

/** The roles the admin may assign. Mirrors `core/catalog_mapping.SemanticRole`. */
export const SEMANTIC_ROLES = [
  'name',
  'description',
  'office',
  'fee',
  'processing_time',
  'requirements',
  'eligibility',
  'contact',
  'valid_from',
  'valid_until',
  'reference',
  'code',
  'category',
  'active',
] as const

/** Roles only one column may hold. Mirrors `SINGLE_VALUED_ROLES` in core. */
export const SINGLE_VALUED_ROLES: ReadonlySet<string> = new Set([
  'name',
  'description',
  'fee',
  'office',
  'processing_time',
  'valid_from',
  'valid_until',
  'active',
  'code',
])

export const DATA_TYPES = ['text', 'number', 'date', 'boolean', 'money', 'list'] as const

/** One row of the query log. The full answer and trace are a click away. */
export interface QueryRunSummary {
  id: number
  query: string
  answer_preview: string | null
  as_of_date: string
  intent: string | null
  chat_model: string | null
  total_ms: number | null
  /** Which step dominated, so "why slow" is answerable while scanning. */
  slowest_stage: string | null
  slowest_ms: number | null
  /** Duration per pipeline step, keyed by stage name. Drives the step columns. */
  stage_ms: Record<string, number>
  dropped_count: number
  kept_count: number
  created_at: string
}

export interface QueryRunPage {
  runs: QueryRunSummary[]
  total: number
}

export interface DroppedClaim {
  text: string
  sources: string[]
  reason: string
  detail?: string
}

export interface QueryRunDetail {
  id: number
  query: string
  answer: string | null
  as_of_date: string
  router_output: Record<string, unknown>
  trace: Record<string, unknown>
  dropped_claims: DroppedClaim[]
  latency_ms: Record<string, number>
  chat_model: string | null
  created_at: string
}

export interface ResetPreview {
  counts: Record<string, number>
  phrase: string
}

export interface ResetResult {
  deleted: Record<string, number>
  kept: string[]
}

export const adminApi = {
  whoami: () => request<{ username: string; lgu_name: string }>('/api/admin/whoami'),
  documents: () => request<DocumentRow[]>('/api/admin/documents'),
  deleteDocument: (id: number) => request<void>(`/api/admin/documents/${id}`, { method: 'DELETE' }),
  jobs: () => request<JobRow[]>('/api/admin/jobs'),
  queryRuns: (limit = 50, offset = 0) =>
    request<QueryRunPage>(`/api/admin/query-runs?limit=${limit}&offset=${offset}`),
  queryRun: (id: number) => request<QueryRunDetail>(`/api/admin/query-runs/${id}`),
  resetPreview: () => request<ResetPreview>('/api/admin/reset'),
  reset: (payload: { documents: boolean; catalog: boolean; query_log: boolean; confirm: string }) =>
    request<ResetResult>('/api/admin/reset', { method: 'POST', body: JSON.stringify(payload) }),
  inspect: (query: string) =>
    request<InspectResult>('/api/admin/inspect', {
      method: 'POST',
      body: JSON.stringify({ query }),
    }),
  models: () => request<ModelsResult>('/api/admin/models'),
  setModels: (payload: Record<string, string>) =>
    request<ModelsResult>('/api/admin/models', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  upload: async (files: File[]): Promise<UploadResult[]> => {
    // FormData sets its own multipart boundary; setting Content-Type by hand
    // omits it and the server rejects the body.
    const form = new FormData()
    for (const file of files) form.append('files', file)
    const response = await fetch('/api/admin/documents', {
      method: 'POST',
      credentials: 'same-origin',
      body: form,
    })
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      throw new ApiError(response.status, body?.detail ?? 'Upload failed')
    }
    return response.json() as Promise<UploadResult[]>
  },

  // -- service catalog (§9.2) ------------------------------------------------ //

  /**
   * Phase 1: propose a mapping. **Writes nothing on the server.**
   *
   * The caller must hold on to the `File`: commit re-sends it, because the
   * server keeps no partial import between the two calls.
   */
  proposeCatalog: (file: File, name: string) =>
    postForm<MappingProposal>('/api/admin/catalog/propose', (form) => {
      form.append('file', file)
      if (name.trim()) form.append('name', name.trim())
    }),

  /** Phase 2: import under the mapping the admin approved. */
  commitCatalog: (
    file: File,
    payload: Omit<CommitPayload, 'source_file'> & { source_file: string },
  ) =>
    postForm<ImportResult>('/api/admin/catalog/commit', (form) => {
      form.append('file', file)
      form.append('payload', JSON.stringify(payload))
    }),

  datasets: () => request<DatasetRow[]>('/api/admin/catalog/datasets'),
  setDatasetActive: (id: number, active: boolean) =>
    request<void>(`/api/admin/catalog/datasets/${id}/active?active=${active}`, { method: 'POST' }),
  deleteDataset: (id: number) =>
    request<void>(`/api/admin/catalog/datasets/${id}`, { method: 'DELETE' }),
}

export interface CommitPayload {
  name: string
  source_file: string
  fields: FieldMapping[]
  replace_existing: boolean
}

/** Multipart POST. As with `upload`, the boundary must come from FormData. */
async function postForm<T>(url: string, fill: (form: FormData) => void): Promise<T> {
  const form = new FormData()
  fill(form)
  const response = await fetch(url, { method: 'POST', credentials: 'same-origin', body: form })
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new ApiError(response.status, body?.detail ?? 'Request failed')
  }
  return response.json() as Promise<T>
}
