/**
 * The reset panel — the most destructive screen in the application.
 *
 * The tests are weighted accordingly: far more of them guard against deleting
 * something the operator did not ask for than check that deletion works.
 */

import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { ResetPanel } from './ResetPanel'
import { server } from '../mocks/server'

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }))
afterEach(() => server.resetHandlers())
afterAll(() => server.close())

const COUNTS = {
  documents: 22,
  sections: 5615,
  chunks: 5958,
  catalog_datasets: 5,
  catalog_rows: 60,
  ingest_jobs: 55,
  query_runs: 120,
}

function serve(counts = COUNTS, onPost?: (body: unknown) => void) {
  server.use(
    http.get('/api/admin/reset', () => HttpResponse.json({ counts, phrase: 'delete all data' })),
    http.post('/api/admin/reset', async ({ request }) => {
      const body = await request.json()
      onPost?.(body)
      return HttpResponse.json({ deleted: { documents: 22, chunks: 5958 }, kept: ['model roles'] })
    }),
  )
}

async function renderPanel() {
  const user = userEvent.setup()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ResetPanel />
    </QueryClientProvider>,
  )
  await screen.findByTestId('reset-submit')
  return user
}

describe('ResetPanel', () => {
  it('shows what will be deleted before anything is deleted', async () => {
    // "delete all data" should be a number the operator has read, not a guess.
    serve()
    await renderPanel()
    expect(screen.getByTestId('reset-documents').closest('label')).toHaveTextContent('22 documents')
    expect(screen.getByTestId('reset-documents').closest('label')).toHaveTextContent('5958 chunks')
  })

  it('warns that there is no undo and no backup', async () => {
    serve()
    await renderPanel()
    expect(screen.getByText(/no undo and no backup/i)).toBeInTheDocument()
  })

  it('says what survives, so the operator is not afraid to use it', async () => {
    serve()
    await renderPanel()
    expect(
      screen.getByText(/model roles, tuning configuration and your admin login/i),
    ).toBeVisible()
  })

  it('is disabled until something is selected AND the phrase is typed', async () => {
    serve()
    const user = await renderPanel()
    expect(screen.getByTestId('reset-submit')).toBeDisabled()

    await user.click(screen.getByTestId('reset-documents'))
    expect(screen.getByTestId('reset-submit')).toBeDisabled()

    await user.type(screen.getByTestId('reset-confirm'), 'delete all data')
    expect(screen.getByTestId('reset-submit')).toBeEnabled()
  })

  it('stays disabled on a nearly-right phrase', async () => {
    serve()
    const user = await renderPanel()
    await user.click(screen.getByTestId('reset-documents'))
    await user.type(screen.getByTestId('reset-confirm'), 'delete all')
    expect(screen.getByTestId('reset-submit')).toBeDisabled()
  })

  it('stays disabled with the phrase but nothing selected', async () => {
    serve()
    const user = await renderPanel()
    await user.type(screen.getByTestId('reset-confirm'), 'delete all data')
    expect(screen.getByTestId('reset-submit')).toBeDisabled()
  })

  it('sends only the stores that were ticked', async () => {
    // The failure that would matter most: clearing the query log because the
    // operator asked to clear documents.
    const posted = vi.fn()
    serve(COUNTS, posted)
    const user = await renderPanel()
    await user.click(screen.getByTestId('reset-documents'))
    await user.type(screen.getByTestId('reset-confirm'), 'delete all data')
    await user.click(screen.getByTestId('reset-submit'))
    await waitFor(() =>
      expect(posted).toHaveBeenCalledWith({
        documents: true,
        catalog: false,
        query_log: false,
        confirm: 'delete all data',
      }),
    )
  })

  it('reports what was actually removed', async () => {
    serve()
    const user = await renderPanel()
    await user.click(screen.getByTestId('reset-documents'))
    await user.type(screen.getByTestId('reset-confirm'), 'delete all data')
    await user.click(screen.getByTestId('reset-submit'))
    const done = await screen.findByTestId('reset-done')
    expect(done).toHaveTextContent('You can upload new data now')
    expect(done).toHaveTextContent('5958 chunks')
  })

  it('clears the form afterwards so a second click cannot re-fire it', async () => {
    serve()
    const user = await renderPanel()
    await user.click(screen.getByTestId('reset-documents'))
    await user.type(screen.getByTestId('reset-confirm'), 'delete all data')
    await user.click(screen.getByTestId('reset-submit'))
    await screen.findByTestId('reset-done')
    expect(screen.getByTestId('reset-submit')).toBeDisabled()
    expect(screen.getByTestId('reset-confirm')).toHaveValue('')
  })

  it('cannot select a store that is already empty', async () => {
    serve({ ...COUNTS, catalog_datasets: 0, catalog_rows: 0 })
    await renderPanel()
    expect(screen.getByTestId('reset-catalog')).toBeDisabled()
    expect(screen.getByTestId('reset-catalog').closest('label')).toHaveTextContent('already empty')
  })

  it('surfaces a server refusal instead of claiming success', async () => {
    server.use(
      http.get('/api/admin/reset', () =>
        HttpResponse.json({ counts: COUNTS, phrase: 'delete all data' }),
      ),
      http.post('/api/admin/reset', () =>
        HttpResponse.json({ detail: 'Nothing was deleted.' }, { status: 409 }),
      ),
    )
    const user = await renderPanel()
    await user.click(screen.getByTestId('reset-documents'))
    await user.type(screen.getByTestId('reset-confirm'), 'delete all data')
    await user.click(screen.getByTestId('reset-submit'))
    expect(await screen.findByTestId('reset-error')).toHaveTextContent('Nothing was deleted')
    expect(screen.queryByTestId('reset-done')).not.toBeInTheDocument()
  })
})
