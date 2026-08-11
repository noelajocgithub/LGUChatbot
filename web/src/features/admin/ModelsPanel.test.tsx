/**
 * The Models panel's commit flow.
 *
 * Selecting from a dropdown used to apply immediately: the running system
 * changed underneath the operator with no moment to check the choice and no
 * signal that anything had happened. Selection is now *staged*, and an explicit
 * Commit applies it and says so.
 *
 * These are also the first tests `AdminShell` has had. The panel controls which
 * model answers residents' questions, so "did the thing I clicked actually take
 * effect" is worth pinning down.
 */

import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { http, HttpResponse } from 'msw'
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { AdminShell } from './AdminShell'
import { server } from '../../mocks/server'

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }))
afterEach(() => server.resetHandlers())
afterAll(() => server.close())

const MODELS = {
  available: [
    {
      name: 'deepseek/deepseek-v4-flash-0731',
      size_gb: 0,
      parameter_size: null,
      capabilities: [],
      provider: 'openrouter',
    },
    {
      name: 'deepseek/deepseek-v4-pro',
      size_gb: 0,
      parameter_size: null,
      capabilities: [],
      provider: 'openrouter',
    },
    {
      name: 'bge-m3:latest',
      size_gb: 1.16,
      parameter_size: null,
      capabilities: [],
      provider: 'ollama',
    },
  ],
  embed: 'bge-m3:latest',
  chat: 'deepseek/deepseek-v4-flash-0731',
  router: 'deepseek/deepseek-v4-flash-0731',
  embed_dim: 1024,
  reranker: 'CrossEncoderReranker(BAAI/bge-reranker-v2-m3)',
  reranker_loaded: true,
  running: [],
  indexed_documents: 22,
  ollama_reachable: true,
  providers: { openrouter: true, ollama: true },
}

function serveModels(overrides = {}, onPost?: (body: unknown) => void) {
  server.use(
    http.get('/api/admin/whoami', () =>
      HttpResponse.json({ username: 'admin', lgu_name: 'City of Butuan' }),
    ),
    http.get('/api/admin/documents', () => HttpResponse.json([])),
    http.get('/api/admin/jobs', () => HttpResponse.json([])),
    http.get('/api/admin/models', () => HttpResponse.json({ ...MODELS, ...overrides })),
    http.post('/api/admin/models', async ({ request }) => {
      const body = await request.json()
      onPost?.(body)
      return HttpResponse.json({ ...MODELS, ...(body as object), ...overrides })
    }),
  )
}

async function openModels() {
  const user = userEvent.setup()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <AdminShell />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await screen.findByTestId('nav-models')
  await user.click(screen.getByTestId('nav-models'))
  await screen.findByTestId('commit-models')
  return user
}

describe('ModelsPanel commit', () => {
  it('offers a Commit button, disabled until something changes', async () => {
    serveModels()
    await openModels()
    expect(screen.getByTestId('commit-models')).toBeDisabled()
  })

  it('does not apply a selection until Commit is clicked', async () => {
    // The behaviour being fixed: choosing from the dropdown used to change the
    // running system immediately.
    const posted = vi.fn()
    serveModels({}, posted)
    const user = await openModels()
    await user.selectOptions(screen.getByLabelText('chat model'), 'deepseek/deepseek-v4-pro')
    expect(posted).not.toHaveBeenCalled()
  })

  it('says plainly that a staged choice is not live yet', async () => {
    serveModels()
    const user = await openModels()
    await user.selectOptions(screen.getByLabelText('chat model'), 'deepseek/deepseek-v4-pro')
    expect(screen.getByTestId('staged-chat')).toHaveTextContent(/not applied yet/i)
    expect(screen.getByTestId('staged-chat')).toHaveTextContent('deepseek/deepseek-v4-flash-0731')
  })

  it('applies the selection on Commit', async () => {
    const posted = vi.fn()
    serveModels({}, posted)
    const user = await openModels()
    await user.selectOptions(screen.getByLabelText('chat model'), 'deepseek/deepseek-v4-pro')
    await user.click(screen.getByTestId('commit-models'))
    await waitFor(() => expect(posted).toHaveBeenCalledWith({ chat: 'deepseek/deepseek-v4-pro' }))
  })

  it('confirms that the model is in use', async () => {
    serveModels()
    const user = await openModels()
    await user.selectOptions(screen.getByLabelText('chat model'), 'deepseek/deepseek-v4-pro')
    await user.click(screen.getByTestId('commit-models'))
    const applied = await screen.findByTestId('models-applied')
    expect(applied).toHaveTextContent('Model selected is applied')
    expect(applied).toHaveTextContent('deepseek/deepseek-v4-pro')
  })

  it('sends only the roles that actually changed', async () => {
    // Re-picking the model already in use must not be sent as a change, or the
    // confirmation would claim to have applied something it did not.
    const posted = vi.fn()
    serveModels({}, posted)
    const user = await openModels()
    await user.selectOptions(screen.getByLabelText('chat model'), 'deepseek/deepseek-v4-pro')
    await user.selectOptions(
      screen.getByLabelText('router model'),
      'deepseek/deepseek-v4-flash-0731',
    )
    await user.click(screen.getByTestId('commit-models'))
    await waitFor(() => expect(posted).toHaveBeenCalledWith({ chat: 'deepseek/deepseek-v4-pro' }))
  })

  it('re-arms Commit only for a genuine change', async () => {
    serveModels()
    const user = await openModels()
    await user.selectOptions(screen.getByLabelText('chat model'), 'deepseek/deepseek-v4-pro')
    expect(screen.getByTestId('commit-models')).toBeEnabled()
    await user.selectOptions(screen.getByLabelText('chat model'), 'deepseek/deepseek-v4-flash-0731')
    expect(screen.getByTestId('commit-models')).toBeDisabled()
  })

  it('clears a stale confirmation when a new choice is staged', async () => {
    // A green "applied" banner sitting beside a dropdown showing something else
    // is the exact confusion this flow exists to prevent.
    serveModels()
    const user = await openModels()
    await user.selectOptions(screen.getByLabelText('chat model'), 'deepseek/deepseek-v4-pro')
    await user.click(screen.getByTestId('commit-models'))
    await screen.findByTestId('models-applied')
    await user.selectOptions(screen.getByLabelText('router model'), 'deepseek/deepseek-v4-pro')
    expect(screen.queryByTestId('models-applied')).not.toBeInTheDocument()
  })

  it('surfaces a rejected model instead of claiming success', async () => {
    server.use(
      http.get('/api/admin/whoami', () =>
        HttpResponse.json({ username: 'admin', lgu_name: 'City of Butuan' }),
      ),
      http.get('/api/admin/documents', () => HttpResponse.json([])),
      http.get('/api/admin/jobs', () => HttpResponse.json([])),
      http.get('/api/admin/models', () => HttpResponse.json(MODELS)),
      http.post('/api/admin/models', () =>
        HttpResponse.json({ detail: "'x' is not available." }, { status: 422 }),
      ),
    )
    const user = await openModels()
    await user.selectOptions(screen.getByLabelText('chat model'), 'deepseek/deepseek-v4-pro')
    await user.click(screen.getByTestId('commit-models'))
    expect(await screen.findByTestId('models-error')).toHaveTextContent('not available')
    expect(screen.queryByTestId('models-applied')).not.toBeInTheDocument()
  })

  it('keeps the embed role on its own typed-confirmation path', async () => {
    // Changing embeddings invalidates every stored vector, so it must never be
    // committable by the same one-click button as chat and router.
    serveModels()
    await openModels()
    expect(screen.getByLabelText('embed model')).toBeInTheDocument()
    expect(screen.getByTestId('commit-models')).toBeDisabled()
  })
})
