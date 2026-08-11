/** Typed client. The single fetch boundary (§4.2). */

export type DocumentStatus =
  | 'active' | 'superseded' | 'repealed' | 'expired' | 'draft' | 'unknown'

export interface HealthComponent { name: string; ok: boolean; detail: string | null }
export interface Health {
  ok: boolean
  lgu_name: string
  app_env: string
  components: HealthComponent[]
  problems: string[]
}

/** Thrown for any non-2xx response so callers branch on status, not shape. */
export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
    this.name = 'ApiError'
  }

  /** 409 is a real product state — indexing in progress — not a failure (§2.6). */
  get isIndexing(): boolean { return this.status === 409 }

  /** The 409 body, when the server sent the structured form. */
  indexing?: IndexingDetail
  get isUnauthenticated(): boolean { return this.status === 401 }
}

/**
 * The single place a non-2xx response becomes an `ApiError`.
 *
 * Every request path goes through it — JSON and multipart alike — so the 409
 * indexing body is understood wherever it arrives, rather than only on the
 * routes someone remembered to handle it on.
 */
export async function errorFrom(response: Response, fallback: string): Promise<ApiError> {
  let detail = fallback
  let indexing: IndexingDetail | undefined
  try {
    const body = await response.json()
    if (typeof body?.detail === 'string') detail = body.detail
    // The 409 body is an object, not a string: it carries the filename and
    // live progress the banner needs.
    else if (body?.detail && typeof body.detail === 'object') {
      indexing = body.detail as IndexingDetail
      detail = indexing.detail
    }
  } catch { /* non-JSON error body; keep the fallback */ }
  const error = new ApiError(response.status, detail)
  error.indexing = indexing
  return error
}

/** Read the body, or nothing at all when the server sent 204. */
export async function readBody<T>(response: Response): Promise<T> {
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  })
  if (!response.ok) throw await errorFrom(response, response.statusText)
  return readBody<T>(response)
}

export interface Source {
  label: string
  /** "chunk" for a document excerpt, "catalog" for a structured service row. */
  source_kind: 'chunk' | 'catalog'
  text: string
  /** Populated for catalog sources: the row's fields, for card rendering. */
  data: Record<string, string> | null
  dataset: string | null
  valid_from: string | null
  valid_until: string | null
  document_id: number | null
  title: string | null
  reference_no: string | null
  status: DocumentStatus | null
  effective_date: string | null
  /** The date is the earliest possible one, not an exact date. The rail says so. */
  effective_date_is_approximate: boolean
  heading_path: string | null
  page: number | null
}

export interface Claim {
  text: string
  sources: string[]
}

export interface ChatAnswer {
  answer: string
  claims: Claim[]
  sources: Source[]
  query_id: string
  as_of: string
  intent: string
  router_fallback: boolean
  has_lapsed_sources: boolean
}

export interface IndexStatus {
  indexing: boolean
  filename: string | null
  progress: number | null
  document_count: number
  chunk_count: number
}

/** Carried on a 409 so the banner can show live progress. */
export interface IndexingDetail {
  detail: string
  filename: string | null
  progress: number | null
}

export const api = {
  health: () => request<Health>('/api/health'),
  status: () => request<IndexStatus>('/api/status'),
  chat: (message: string, asOf?: string) =>
    request<ChatAnswer>('/api/chat', {
      method: 'POST',
      body: JSON.stringify({ message, as_of: asOf ?? null }),
    }),
}


/*
 * The admin client deliberately lives in `lib/adminApi.ts`, not here.
 *
 * This module is imported by the user surface, so anything in it lands in a
 * chunk the user's index.html loads. Keeping `/api/admin/*` strings out of it
 * is what keeps the user bundle free of any trace of the admin surface
 * (§1, §2.7) — `test_user_bundle_purity` fails loudly if they move back.
 */
