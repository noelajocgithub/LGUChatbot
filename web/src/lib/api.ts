/** Typed client. The single fetch boundary (§4.2). */

export type DocumentStatus = 'active' | 'superseded' | 'repealed' | 'expired' | 'draft' | 'unknown'

export interface HealthComponent {
  name: string
  ok: boolean
  detail: string | null
}
export interface Health {
  ok: boolean
  lgu_name: string
  app_env: string
  components: HealthComponent[]
  problems: string[]
}

/** Thrown for any non-2xx response so callers branch on status, not shape. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message)
    this.name = 'ApiError'
  }

  /** 409 is a real product state — indexing in progress — not a failure (§2.6). */
  get isIndexing(): boolean {
    return this.status === 409
  }

  /** The 409 body, when the server sent the structured form. */
  indexing?: IndexingDetail
  get isUnauthenticated(): boolean {
    return this.status === 401
  }
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  })
  if (!response.ok) {
    let detail = response.statusText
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
    } catch {
      /* non-JSON error body; keep the status text */
    }
    const error = new ApiError(response.status, detail)
    error.indexing = indexing
    throw error
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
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

/** One pipeline step, as announced by the `start` event. */
export interface ChatStep {
  stage: string
  label: string
}

export interface ChatStreamHandlers {
  onStart?: (steps: ChatStep[]) => void
  onStage?: (step: ChatStep & { took_ms: number }) => void
}

/**
 * Parse an SSE body incrementally.
 *
 * Written by hand rather than using `EventSource`, which only issues GET
 * requests — the question has to go in a POST body. Frames are separated by a
 * blank line, and a chunk boundary can fall anywhere, so the tail is carried
 * over rather than assumed to be a whole frame.
 */
async function readEventStream(
  response: Response,
  onEvent: (event: string, data: unknown) => void,
): Promise<void> {
  const reader = response.body?.getReader()
  if (!reader) throw new ApiError(500, 'The browser gave no readable response body.')
  const decoder = new TextDecoder()
  let buffer = ''

  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let split = buffer.indexOf('\n\n')
    while (split !== -1) {
      const frame = buffer.slice(0, split)
      buffer = buffer.slice(split + 2)
      let name = ''
      let payload = ''
      for (const line of frame.split('\n')) {
        if (line.startsWith('event: ')) name = line.slice(7)
        else if (line.startsWith('data: ')) payload = line.slice(6)
      }
      if (name) {
        try {
          onEvent(name, payload ? JSON.parse(payload) : null)
        } catch {
          // A malformed frame must not abort a stream that is still delivering
          // the answer — the answer event is the one that matters.
        }
      }
      split = buffer.indexOf('\n\n')
    }
  }
}

export const api = {
  health: () => request<Health>('/api/health'),
  status: () => request<IndexStatus>('/api/status'),
  chat: (message: string, asOf?: string) =>
    request<ChatAnswer>('/api/chat', {
      method: 'POST',
      body: JSON.stringify({ message, as_of: asOf ?? null }),
    }),

  /**
   * The same answer as `chat`, with progress events along the way.
   *
   * Resolves with the answer, so callers await it exactly as before; the
   * handlers are side-channel. Errors are raised as `ApiError` to match
   * `chat`, including the 409-while-indexing case.
   */
  chatStream: async (
    message: string,
    handlers: ChatStreamHandlers = {},
    asOf?: string,
  ): Promise<ChatAnswer> => {
    const response = await fetch('/api/chat/stream', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message, as_of: asOf ?? null }),
    })
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      throw new ApiError(response.status, body?.detail ?? 'The assistant is unavailable.')
    }

    let answer: ChatAnswer | null = null
    let failure: ApiError | null = null

    await readEventStream(response, (event, data) => {
      if (event === 'start') handlers.onStart?.((data as { steps: ChatStep[] }).steps)
      else if (event === 'stage') handlers.onStage?.(data as ChatStep & { took_ms: number })
      else if (event === 'answer') answer = data as ChatAnswer
      else if (event === 'indexing') {
        const detail = data as IndexingDetail
        const error = new ApiError(409, detail.detail ?? 'Indexing in progress')
        error.indexing = detail
        failure = error
      } else if (event === 'error') failure = new ApiError(500, (data as { detail: string }).detail)
    })

    if (failure) throw failure
    if (!answer) throw new ApiError(500, 'The answer never arrived. Check the API log.')
    return answer
  },
}

/*
 * The admin client deliberately lives in `lib/adminApi.ts`, not here.
 *
 * This module is imported by the user surface, so anything in it lands in a
 * chunk the user's index.html loads. Keeping `/api/admin/*` strings out of it
 * is what keeps the user bundle free of any trace of the admin surface
 * (§1, §2.7) — `test_user_bundle_purity` fails loudly if they move back.
 */
