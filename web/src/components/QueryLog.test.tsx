/**
 * The query log (admin). What was asked, what came back, what was refused.
 *
 * The value of a *list* over the inspector is triage: an operator scanning it
 * needs to see which questions the system answered badly without opening each
 * one. So the tests centre on the outcome column and on the detail actually
 * carrying the refused claims — not on the table rendering.
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { afterAll, afterEach, beforeAll, describe, expect, it } from 'vitest'
import userEvent from '@testing-library/user-event'
import { QueryLog, PIPELINE_STEPS, formatDuration, outcomeOf, stepColumnsFor } from './QueryLog'
import { server } from '../mocks/server'

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }))
afterEach(() => server.resetHandlers())
afterAll(() => server.close())

function run(overrides: Partial<Record<string, unknown>> = {}) {
  return {
    id: 1,
    query: 'how much is a business permit',
    answer_preview: 'The business permit fee for a new establishment is P500.',
    as_of_date: '2026-08-05',
    intent: 'factual_lookup',
    chat_model: 'llama3.1:8b',
    total_ms: 28350,
    slowest_stage: 'generate',
    slowest_ms: 75273.38,
    stage_ms: {
      router: 5916.72,
      vector: 124.97,
      keyword: 57.95,
      reference: 0.05,
      catalog: 0.02,
      fusion: 0.24,
      rerank: 7818.36,
      assembly: 18.29,
      generate: 75273.38,
    },
    dropped_count: 0,
    kept_count: 1,
    created_at: '2026-08-05T09:15:00Z',
    ...overrides,
  }
}

function servePage(runs: unknown[], total = runs.length) {
  server.use(http.get('/api/admin/query-runs', () => HttpResponse.json({ runs, total })))
}

function serveDetail(detail: Record<string, unknown>) {
  server.use(http.get('/api/admin/query-runs/:id', () => HttpResponse.json(detail)))
}

function renderLog() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <QueryLog />
    </QueryClientProvider>,
  )
}

describe('outcomeOf', () => {
  it('calls a run with no surviving claims a no answer', () => {
    expect(outcomeOf(run({ kept_count: 0, dropped_count: 2 }) as never)).toBe('no answer')
  })

  it('calls a run with some claims dropped partial', () => {
    expect(outcomeOf(run({ kept_count: 3, dropped_count: 1 }) as never)).toBe('partial')
  })

  it('calls a clean run answered', () => {
    expect(outcomeOf(run({ kept_count: 3, dropped_count: 0 }) as never)).toBe('answered')
  })

  it('does not call an empty log entry answered just because nothing dropped', () => {
    // kept 0 / dropped 0 means the generator returned nothing parseable. That
    // is a failure, and reporting it as "answered" would hide the worst case.
    expect(outcomeOf(run({ kept_count: 0, dropped_count: 0 }) as never)).toBe('no answer')
  })
})

describe('formatDuration', () => {
  it('keeps sub-second timings in milliseconds', () => {
    expect(formatDuration(420)).toBe('420ms')
  })

  it('rounds the long ones to seconds, because nobody tunes by the millisecond', () => {
    expect(formatDuration(28350)).toBe('28.4s')
  })

  it('renders a missing timing as a dash rather than NaN', () => {
    expect(formatDuration(null)).toBe('—')
  })
})

describe('QueryLog', () => {
  it('lists what was asked and what came back', async () => {
    servePage([run()])
    renderLog()
    expect(await screen.findByText('how much is a business permit')).toBeInTheDocument()
    expect(
      screen.getByText('The business permit fee for a new establishment is P500.'),
    ).toBeInTheDocument()
    expect(screen.getByText('llama3.1:8b')).toBeInTheDocument()
  })

  it('says plainly when a question got no answer', async () => {
    servePage([run({ answer_preview: null, kept_count: 0, dropped_count: 2 })])
    renderLog()
    expect(await screen.findByText('No answer was returned.')).toBeInTheDocument()
    expect(screen.getByText('no answer')).toBeInTheDocument()
    expect(screen.getByText('2 dropped')).toBeInTheDocument()
  })

  it('invites the first question rather than showing an empty table', async () => {
    servePage([], 0)
    renderLog()
    expect(await screen.findByText('No questions yet')).toBeInTheDocument()
  })

  it('reports how much of the log it is not showing', async () => {
    servePage([run()], 132)
    renderLog()
    expect(await screen.findByText(/132 questions recorded/)).toBeInTheDocument()
  })

  it('opens one run to show the full answer and the refused claims', async () => {
    const user = userEvent.setup()
    servePage([run()])
    serveDetail({
      id: 1,
      query: 'how much is a business permit',
      answer: 'The business permit fee for a new establishment is P500.',
      as_of_date: '2026-08-05',
      router_output: { intent: 'factual_lookup' },
      trace: { stages: [] },
      dropped_claims: [
        {
          text: 'The fee for a sanitary permit is PHP 1,000.00.',
          sources: ['S1'],
          reason: 'no_text_overlap',
        },
      ],
      latency_ms: {},
      chat_model: 'llama3.1:8b',
      created_at: '2026-08-05T09:15:00Z',
    })
    renderLog()

    await user.click(await screen.findByRole('button', { name: 'how much is a business permit' }))

    const detail = await screen.findByTestId('run-detail')
    expect(within(detail).getByText(/Refused by the citation guard \(1\)/)).toBeInTheDocument()
    expect(
      within(detail).getByText('The fee for a sanitary permit is PHP 1,000.00.'),
    ).toBeInTheDocument()
    expect(within(detail).getByText(/no_text_overlap/)).toBeInTheDocument()
  })

  it('surfaces a failed read instead of an empty log that looks like no traffic', async () => {
    // An empty table and a broken endpoint look identical, and one of them
    // means "nobody is using this" — the wrong thing to conclude from a 500.
    server.use(
      http.get('/api/admin/query-runs', () =>
        HttpResponse.json({ detail: 'boom' }, { status: 500 }),
      ),
    )
    renderLog()
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/could not be read/i))
  })

  it('does not offer paging when everything already fits on the page', async () => {
    servePage([run()], 1)
    renderLog()
    await screen.findByText('how much is a business permit')
    expect(screen.queryByRole('button', { name: 'Older' })).not.toBeInTheDocument()
  })
})

describe('stepColumnsFor', () => {
  it('keeps the pipeline order regardless of what a run happens to contain', () => {
    // Deriving column order per row would put a step in a different place on
    // different rows, which destroys the only thing a column is for.
    const shuffled = { stage_ms: { generate: 1, router: 2 } } as never
    expect(stepColumnsFor([shuffled])).toEqual([...PIPELINE_STEPS])
  })

  it('appends a stage it does not know about rather than hiding its time', () => {
    const relaxed = { stage_ms: { router: 1, 'vector:relaxed': 9 } } as never
    const columns = stepColumnsFor([relaxed])
    expect(columns).toContain('vector:relaxed')
    expect(columns.slice(0, PIPELINE_STEPS.length)).toEqual([...PIPELINE_STEPS])
  })

  it('returns the canonical steps even for an empty page', () => {
    expect(stepColumnsFor([])).toEqual([...PIPELINE_STEPS])
  })
})

describe('QueryLog step columns', () => {
  it('gives every pipeline step its own column', async () => {
    servePage([run()])
    renderLog()
    await screen.findByText('how much is a business permit')
    for (const step of PIPELINE_STEPS) {
      expect(screen.getByRole('columnheader', { name: step })).toBeInTheDocument()
    }
  })

  it('shows each step its time and its share', async () => {
    servePage([run()])
    renderLog()
    expect(await screen.findByText('75.3s')).toBeInTheDocument()
    expect(screen.getByText('84.4%')).toBeInTheDocument()
    expect(screen.getByText('7.8s')).toBeInTheDocument()
    expect(screen.getByText('8.8%')).toBeInTheDocument()
  })

  it('distinguishes a step that did not run from one that ran instantly', async () => {
    // The catalog is skipped entirely on a document-only query. Rendering that
    // as 0ms would claim it ran and cost nothing, which is a different fact.
    servePage([run({ stage_ms: { router: 100, generate: 900 } })])
    renderLog()
    await screen.findByText('how much is a business permit')
    expect(screen.getAllByText('—').length).toBeGreaterThan(0)
  })

  it('still shows the end-to-end total alongside the steps', async () => {
    servePage([run()])
    renderLog()
    expect(await screen.findByRole('columnheader', { name: 'Total' })).toBeInTheDocument()
    expect(screen.getByText('28.4s')).toBeInTheDocument()
  })

  it('shares are computed per run, so two rows do not distort each other', async () => {
    servePage([
      run({ id: 1, stage_ms: { router: 500, generate: 500 }, slowest_stage: 'generate' }),
      run({ id: 2, stage_ms: { router: 100, generate: 900 }, slowest_stage: 'generate' }),
    ])
    renderLog()
    await screen.findAllByText('how much is a business permit')
    expect(screen.getAllByText('50.0%')).toHaveLength(2)
    expect(screen.getByText('90.0%')).toBeInTheDocument()
    expect(screen.getByText('10.0%')).toBeInTheDocument()
  })
})
