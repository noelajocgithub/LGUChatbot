/**
 * A failed request must never render as an empty, working panel.
 *
 * React Query hands back `undefined` data whether the list is empty or the
 * request failed, so `documents.data ?? []` draws the same table for "no
 * documents yet" and "the database is down". These tests pin the difference,
 * and pin that a *server* failure on `whoami` is not treated as a signed-out
 * admin — that sends them to a login form that cannot help.
 */

import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { http, HttpResponse } from 'msw'
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { AdminShell } from './AdminShell'
import { server } from '../../mocks/server'

const navigate = vi.fn()
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => navigate }
})

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }))
afterEach(() => {
  server.resetHandlers()
  navigate.mockReset()
})
afterAll(() => server.close())

function signedIn() {
  server.use(
    http.get('/api/admin/whoami', () =>
      HttpResponse.json({ username: 'admin', lgu_name: 'City of Butuan' }),
    ),
    http.get('/api/admin/jobs', () => HttpResponse.json([])),
  )
}

function renderAdmin() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <AdminShell />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('a failed load in the library', () => {
  it('says so instead of drawing an empty table', async () => {
    signedIn()
    server.use(
      http.get('/api/admin/documents', () =>
        HttpResponse.json({ detail: 'database is down' }, { status: 500 }),
      ),
    )

    renderAdmin()

    const note = await screen.findByRole('alert')
    expect(note).toHaveTextContent('The document list could not be read')
    expect(note).toHaveTextContent('database is down')
  })
})

describe('a failed model list', () => {
  it('stops saying "Loading…" for a request that is over', async () => {
    signedIn()
    server.use(
      http.get('/api/admin/documents', () => HttpResponse.json([])),
      http.get('/api/admin/models', () =>
        HttpResponse.json({ detail: 'Ollama unreachable' }, { status: 502 }),
      ),
    )

    renderAdmin()
    await userEvent.click(await screen.findByTestId('nav-models'))

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('The model list could not be read'),
    )
    expect(screen.queryByText('Loading models…')).not.toBeInTheDocument()
  })
})

describe('a whoami that fails for a reason other than authentication', () => {
  it('reports the failure rather than bouncing to the login form', async () => {
    server.use(
      http.get('/api/admin/whoami', () =>
        HttpResponse.json({ detail: 'database is down' }, { status: 500 }),
      ),
    )

    renderAdmin()

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The session could not be checked',
    )
    expect(navigate).not.toHaveBeenCalled()
  })

  it('still redirects when the session has actually expired', async () => {
    // The default handler answers `whoami` with 401.
    renderAdmin()

    await waitFor(() => expect(navigate).toHaveBeenCalledWith('/admin/login', { replace: true }))
  })
})
