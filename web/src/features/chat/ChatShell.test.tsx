import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterAll, afterEach, beforeAll, describe, expect, it } from 'vitest'
import { ChatShell } from './ChatShell'
import { http, HttpResponse } from 'msw'
import userEvent from '@testing-library/user-event'
import { server } from '../../mocks/server'
import { statusFixture } from '../../mocks/handlers'

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }))
afterEach(() => server.resetHandlers())
afterAll(() => server.close())

function renderShell() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <ChatShell />
    </QueryClientProvider>,
  )
}

describe('ChatShell', () => {
  it('names the LGU from the health endpoint', async () => {
    renderShell()
    await waitFor(() => expect(screen.getAllByText(/City of Butuan/).length).toBeGreaterThan(0))
  })

  it('shows an empty state naming what it can answer, in plain language', async () => {
    renderShell()
    expect(await screen.findByText(/Ask about local ordinances/)).toBeInTheDocument()
    expect(screen.getByTestId('empty-state')).toHaveTextContent(/superseded/)
  })

  it('says so plainly when nothing is indexed yet', async () => {
    // §10: the user chat states that nothing is indexed, rather than inviting
    // questions it cannot possibly answer.
    server.use(
      http.get('/api/status', () =>
        HttpResponse.json({
          ...statusFixture,
          document_count: 0,
          chunk_count: 0,
        }),
      ),
    )
    renderShell()
    expect(await screen.findByText(/Nothing is indexed yet/)).toBeInTheDocument()
  })

  it('answers a question with citations', async () => {
    renderShell()
    await screen.findByTestId('empty-state')
    await userEvent.type(screen.getByLabelText('Your question'), 'business permit fee')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
    expect(await screen.findByTestId('answer')).toHaveTextContent('five hundred pesos')
    expect(screen.getByTestId('rail-stamp-S1')).toBeInTheDocument()
  })

  it('renders the indexing banner on a 409, not an error', async () => {
    // §2.6: a real product state.
    server.use(
      http.post('/api/chat', () =>
        HttpResponse.json(
          {
            detail: {
              detail: 'Indexing in progress — chat resumes when it finishes.',
              filename: 'Ord._6815-2023.json',
              progress: 0.4,
            },
          },
          { status: 409 },
        ),
      ),
    )
    renderShell()
    await screen.findByTestId('empty-state')
    await userEvent.type(screen.getByLabelText('Your question'), 'permit')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
    expect(await screen.findByTestId('indexing-banner')).toHaveTextContent('Indexing in progress')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('opens the source panel from a citation chip', async () => {
    renderShell()
    await screen.findByTestId('empty-state')
    await userEvent.type(screen.getByLabelText('Your question'), 'permit')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
    await screen.findByTestId('answer')
    await userEvent.click(screen.getByTestId('chip-0-S1'))
    expect(await screen.findByTestId('source-panel')).toHaveTextContent('6815-2023')
  })

  it('renders no admin affordance of any kind', async () => {
    const { container } = renderShell()
    await screen.findByTestId('empty-state')
    expect(container.innerHTML.toLowerCase()).not.toContain('admin')
    expect(container.querySelector('a[href*="admin"]')).toBeNull()
  })
})
