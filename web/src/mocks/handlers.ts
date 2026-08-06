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

export const handlers = [
  http.get('/api/health', () => HttpResponse.json(healthFixture)),
  http.get('/api/status', () => HttpResponse.json(statusFixture)),
  http.post('/api/chat', () => HttpResponse.json<ChatAnswer>(answerFixture)),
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
