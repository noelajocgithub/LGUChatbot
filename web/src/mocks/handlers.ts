import { http, HttpResponse } from 'msw'
import type { ChatAnswer, Health, IndexStatus } from '../lib/api'
import { answerFixture } from './fixtures'

export const healthFixture: Health = {
  ok: true,
  lgu_name: 'City of Butuan',
  app_env: 'test',
  components: [
    { name: 'database', ok: true, detail: null },
    { name: 'embed_dim', ok: true, detail: '1024' },
    { name: 'admin_auth', ok: true, detail: null },
  ],
  problems: [],
}

export const statusFixture: IndexStatus = {
  indexing: false,
  filename: null,
  progress: null,
  document_count: 19,
  chunk_count: 1683,
}

/** The pipeline steps the real server announces, in order. */
export const chatSteps = [
  { stage: 'router', label: 'Understanding the question' },
  { stage: 'vector', label: 'Searching by meaning' },
  { stage: 'keyword', label: 'Searching by keyword' },
  { stage: 'reference', label: 'Checking ordinance numbers' },
  { stage: 'catalog', label: 'Checking the service catalogue' },
  { stage: 'fusion', label: 'Combining results' },
  { stage: 'rerank', label: 'Ranking the best passages' },
  { stage: 'assembly', label: 'Reading the passages' },
  { stage: 'generate', label: 'Writing the answer' },
]

function frame(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

/** A complete, well-formed event stream for one answered question. */
export function sseBody(answer: ChatAnswer, steps = chatSteps): string {
  return (
    frame('start', { steps }) +
    steps.map((s) => frame('stage', { ...s, took_ms: 1 })).join('') +
    frame('answer', answer)
  )
}

/**
 * jsdom's `Response` does not expose a readable body for a plain string, and
 * the client reads the stream with a reader — so the body is built as a real
 * `ReadableStream` here rather than relying on `HttpResponse.text`.
 */
export function sseStream(body: string) {
  const stream = new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(body))
      controller.close()
    },
  })
  return new HttpResponse(stream, {
    headers: { 'Content-Type': 'text/event-stream' },
  })
}

export const handlers = [
  http.get('/api/health', () => HttpResponse.json(healthFixture)),
  http.get('/api/status', () => HttpResponse.json(statusFixture)),
  http.post('/api/chat', () => HttpResponse.json<ChatAnswer>(answerFixture)),

  // The user surface now calls the streaming endpoint. The default handler
  // replays a complete, well-formed SSE body — `sseBody` is exported so a test
  // can build a slower or a failing stream from the same shape.
  http.post('/api/chat/stream', () => sseStream(sseBody(answerFixture))),
  http.get('/api/admin/whoami', () =>
    HttpResponse.json({ detail: 'Not authenticated' }, { status: 401 }),
  ),
  http.post('/api/admin/login', async ({ request }) => {
    const body = (await request.json()) as { username: string; password: string }
    if (body.username === 'admin' && body.password === 'correct') {
      return HttpResponse.json({ username: 'admin' })
    }
    return HttpResponse.json({ detail: 'Invalid username or password' }, { status: 401 })
  }),
]
