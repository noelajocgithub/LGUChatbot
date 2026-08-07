import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterAll, afterEach, beforeAll, describe, expect, it } from 'vitest'
import { ChatShell } from './ChatShell'
import { http, HttpResponse } from 'msw'
import userEvent from '@testing-library/user-event'
import { server } from '../../mocks/server'
import { chatSteps, sseStream, statusFixture } from '../../mocks/handlers'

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

/**
 * A stream that opens, announces its steps, then stays open until released.
 * Needed because the interesting states — "still working", "field still
 * usable" — only exist while the response is in flight.
 */
function heldStream() {
  let release: () => void = () => {}
  const body = new ReadableStream({
    start(controller) {
      const encoder = new TextEncoder()
      controller.enqueue(
        encoder.encode(`event: start\ndata: ${JSON.stringify({ steps: chatSteps })}\n\n`),
      )
      release = () => {
        controller.enqueue(
          encoder.encode(
            `event: answer\ndata: ${JSON.stringify({ answer: 'done', claims: [], sources: [] })}\n\n`,
          ),
        )
        controller.close()
      }
    },
  })
  const response = new HttpResponse(body, { headers: { 'Content-Type': 'text/event-stream' } })
  return { response, release: () => release() }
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

  it('shows the waiting indicator at the composer while a question is in flight', async () => {
    // The whole point of the change: the indicator must be reachable without
    // scrolling. It now lives inside the fixed composer bar, so its presence
    // there is the assertion — a transcript-area indicator passed the old
    // version of this test while being invisible on a short window.
    const held = heldStream()
    server.use(http.post('/api/chat/stream', () => held.response))
    renderShell()
    await screen.findByTestId('empty-state')
    await userEvent.type(screen.getByLabelText('Your question'), 'business permit fee')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))

    const indicator = await screen.findByTestId('pending-indicator')
    expect(indicator).toHaveTextContent(/understanding the question/i)
    held.release()
  })

  it('leaves the question field usable while waiting', async () => {
    // A greyed-out input is indistinguishable from a broken one, which is how
    // this was reported in the first place. Only the submit is blocked.
    const held = heldStream()
    server.use(http.post('/api/chat/stream', () => held.response))
    renderShell()
    await screen.findByTestId('empty-state')
    const field = screen.getByLabelText('Your question')
    await userEvent.type(field, 'business permit fee')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))

    await screen.findByTestId('pending-indicator')
    expect(field).not.toBeDisabled()
    expect(screen.getByRole('button', { name: 'Ask' })).toBeDisabled()
    held.release()
  })

  it('renders the indexing banner as a state, not an error', async () => {
    // §2.6: a real product state. Over SSE it arrives as an `indexing` event
    // rather than a 409 status, and must still reach the banner unchanged.
    server.use(
      http.post('/api/chat/stream', () =>
        sseStream(
          `event: indexing\ndata: ${JSON.stringify({
            detail: 'Indexing in progress — chat resumes when it finishes.',
            filename: 'Ord._6815-2023.json',
            progress: 0.4,
          })}\n\n`,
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
