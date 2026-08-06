/**
 * The two-phase catalog import, end to end through the shell (§9.2).
 *
 * The component tests cover the review table's rules. What is only testable
 * here is the wiring between the two phases: the server writes nothing on
 * propose and keeps no partial import, so the browser has to hold the file and
 * re-send the *edited* mapping on commit. Getting that wrong imports the
 * proposal the admin just corrected — silently, and with no error anywhere.
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { http, HttpResponse } from 'msw'
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { AdminShell } from './AdminShell'
import { server } from '../../mocks/server'

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }))
afterEach(() => {
  server.resetHandlers()
  vi.restoreAllMocks()
})
afterAll(() => server.close())

/**
 * Multipart requests are asserted at the `fetch` boundary, not in an MSW
 * handler, and that is a limitation of the environment rather than a choice.
 *
 * jsdom's `Request` does not implement FormData bodies: it stringifies them to
 * the literal `"[object FormData]"` and sets `text/plain`. So `request.formData()`
 * inside a handler throws, and the file and payload are simply not there to
 * inspect. Wrapping `fetch` sees the real FormData the client built, which is
 * the thing under test. Everything else still goes through MSW.
 */
function captureMultipart(responses: Record<string, unknown>) {
  const sent: Array<{ url: string; form: FormData }> = []
  const original = globalThis.fetch
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = typeof input === 'string' ? input : (input as Request).url
    const body = init?.body
    for (const [path, payload] of Object.entries(responses)) {
      if (url.includes(path) && body instanceof FormData) {
        sent.push({ url, form: body })
        if (payload instanceof Response) return payload.clone()
        return new Response(JSON.stringify(payload), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
    }
    return original(input, init)
  })
  return sent
}

function fieldsOf(form: FormData) {
  const payload = form.get('payload')
  return JSON.parse(String(payload)).fields as Array<{
    source_column: string
    semantic_role: string | null
  }>
}

const PROPOSAL = {
  name: "Citizen's Charter",
  source_file: 'services.csv',
  total_rows: 15,
  notes: [],
  preview: [
    {
      service_name: 'New Business Permit',
      fee_name: 'Permit Fee',
      amount: '1200',
    },
  ],
  fields: [
    {
      source_column: 'Service Name',
      field_key: 'service_name',
      label: 'Service Name',
      data_type: 'text' as const,
      semantic_role: 'name',
      searchable: true,
      display_order: 0,
      rationale: "matched 'name'",
      needs_llm: false,
      samples: ['New Business Permit'],
    },
    {
      source_column: 'fee_name',
      field_key: 'fee_name',
      label: 'Fee Name',
      data_type: 'text' as const,
      semantic_role: 'fee',
      searchable: true,
      display_order: 1,
      rationale: "matched 'fee'",
      needs_llm: false,
      samples: ['Permit Fee'],
    },
  ],
}

const IMPORTED = {
  dataset_id: 3,
  name: "Citizen's Charter",
  rows_imported: 15,
  rows_inactive: 1,
  deactivated_datasets: [1],
  notes: [
    '1 row(s) are past their validity window and were imported inactive',
    'deactivated 1 earlier version(s) of this dataset',
  ],
}

function authenticated() {
  server.use(
    http.get('/api/admin/whoami', () =>
      HttpResponse.json({ username: 'admin', lgu_name: 'City of Butuan' }),
    ),
    http.get('/api/admin/documents', () => HttpResponse.json([])),
    http.get('/api/admin/jobs', () => HttpResponse.json([])),
    http.get('/api/admin/catalog/datasets', () => HttpResponse.json([])),
  )
}

function renderAdmin() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <AdminShell />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

async function openCatalogTab(user: ReturnType<typeof userEvent.setup>) {
  await screen.findByTestId('nav-catalog')
  await user.click(screen.getByTestId('nav-catalog'))
}

function csv() {
  return new File(['Service Name,fee_name\nNew Business Permit,Permit Fee\n'], 'services.csv', {
    type: 'text/csv',
  })
}

describe('CatalogPanel', () => {
  it('proposes a mapping without importing anything', async () => {
    const user = userEvent.setup()
    authenticated()
    const sent = captureMultipart({
      '/catalog/propose': PROPOSAL,
      '/catalog/commit': {},
    })

    renderAdmin()
    await openCatalogTab(user)
    await user.upload(screen.getByLabelText('Upload a catalog file'), csv())

    expect(await screen.findByTestId('mapping-review')).toBeInTheDocument()
    expect(sent).toHaveLength(1)
    expect(sent[0]!.url).toContain('/catalog/propose')
    expect((sent[0]!.form.get('file') as File).name).toBe('services.csv')
  })

  it('commits the mapping as edited, not as proposed', async () => {
    const user = userEvent.setup()
    authenticated()
    const sent = captureMultipart({
      '/catalog/propose': PROPOSAL,
      '/catalog/commit': IMPORTED,
    })

    renderAdmin()
    await openCatalogTab(user)
    await user.upload(screen.getByLabelText('Upload a catalog file'), csv())
    await screen.findByTestId('mapping-review')

    // The admin overrules the rules: `fee_name` is a label, not an amount.
    await user.selectOptions(screen.getByLabelText('Role for fee_name'), '')
    await user.click(screen.getByRole('button', { name: /Import 15 row/ }))

    await waitFor(() => expect(sent).toHaveLength(2))
    const fields = fieldsOf(sent[1]!.form)
    expect(fields.find((f) => f.source_column === 'fee_name')!.semantic_role).toBeNull()
    // The untouched column still goes as proposed.
    expect(fields.find((f) => f.source_column === 'Service Name')!.semantic_role).toBe('name')
  })

  it('re-sends the file with the commit, since the server kept nothing', async () => {
    const user = userEvent.setup()
    authenticated()
    const sent = captureMultipart({
      '/catalog/propose': PROPOSAL,
      '/catalog/commit': IMPORTED,
    })

    renderAdmin()
    await openCatalogTab(user)
    await user.upload(screen.getByLabelText('Upload a catalog file'), csv())
    await screen.findByTestId('mapping-review')
    await user.click(screen.getByRole('button', { name: /Import 15 row/ }))

    await waitFor(() => expect(sent).toHaveLength(2))
    const file = sent[1]!.form.get('file')
    expect(file).toBeInstanceOf(File)
    expect((file as File).name).toBe('services.csv')
  })

  it('reports what the import did, including the deactivated predecessor', async () => {
    const user = userEvent.setup()
    authenticated()
    captureMultipart({
      '/catalog/propose': PROPOSAL,
      '/catalog/commit': IMPORTED,
    })

    renderAdmin()
    await openCatalogTab(user)
    await user.upload(screen.getByLabelText('Upload a catalog file'), csv())
    await screen.findByTestId('mapping-review')
    await user.click(screen.getByRole('button', { name: /Import 15 row/ }))

    const result = await screen.findByTestId('import-result')
    expect(result).toHaveTextContent('Imported 15 row(s)')
    expect(result).toHaveTextContent('past their validity window')
    expect(result).toHaveTextContent('deactivated 1 earlier version')
  })

  it('surfaces a rejected file instead of failing silently', async () => {
    const user = userEvent.setup()
    authenticated()
    captureMultipart({
      '/catalog/propose': new Response(
        JSON.stringify({ detail: 'the file has no readable header row' }),
        { status: 422, headers: { 'Content-Type': 'application/json' } },
      ),
    })

    renderAdmin()
    await openCatalogTab(user)
    await user.upload(screen.getByLabelText('Upload a catalog file'), csv())

    expect(await screen.findByRole('alert')).toHaveTextContent('no readable header row')
    expect(screen.queryByTestId('mapping-review')).not.toBeInTheDocument()
  })

  it('lists imported datasets with the roles that were mapped', async () => {
    const user = userEvent.setup()
    authenticated()
    server.use(
      http.get('/api/admin/catalog/datasets', () =>
        HttpResponse.json([
          {
            id: 1,
            name: "Citizen's Charter",
            source_file: 'services.csv',
            row_count: 15,
            active: true,
            imported_at: '2026-08-05T00:00:00Z',
            fields: PROPOSAL.fields,
          },
        ]),
      ),
    )

    renderAdmin()
    await openCatalogTab(user)

    const table = await screen.findByTestId('dataset-table')
    expect(within(table).getByText("Citizen's Charter")).toBeInTheDocument()
    expect(table).toHaveTextContent('name, fee')
    expect(table).toHaveTextContent('active')
  })

  it('deactivates a dataset without deleting it', async () => {
    const user = userEvent.setup()
    let deactivated: string | null = null
    authenticated()
    server.use(
      http.get('/api/admin/catalog/datasets', () =>
        HttpResponse.json([
          {
            id: 4,
            name: 'Serbisyo',
            source_file: 'serbisyo.csv',
            row_count: 5,
            active: true,
            imported_at: '2026-08-05T00:00:00Z',
            fields: [],
          },
        ]),
      ),
      http.post('/api/admin/catalog/datasets/4/active', ({ request }) => {
        deactivated = new URL(request.url).searchParams.get('active')
        return new HttpResponse(null, { status: 204 })
      }),
    )

    renderAdmin()
    await openCatalogTab(user)
    await user.click(await screen.findByTestId('toggle-dataset-4'))

    await waitFor(() => expect(deactivated).toBe('false'))
  })

  it('confirms before deleting a dataset, naming the row count', async () => {
    const user = userEvent.setup()
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    authenticated()
    server.use(
      http.get('/api/admin/catalog/datasets', () =>
        HttpResponse.json([
          {
            id: 4,
            name: 'Serbisyo',
            source_file: 'serbisyo.csv',
            row_count: 5,
            active: true,
            imported_at: '2026-08-05T00:00:00Z',
            fields: [],
          },
        ]),
      ),
    )

    renderAdmin()
    await openCatalogTab(user)
    await user.click(await screen.findByTestId('delete-dataset-4'))

    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('5 row(s)'))
    // Deactivating is offered as the reversible alternative.
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('Deactivating instead'))
    confirm.mockRestore()
  })
})
