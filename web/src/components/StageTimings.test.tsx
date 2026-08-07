/**
 * Per-stage timings.
 *
 * A total tells an operator a query was slow; only the breakdown tells them
 * which step to go and fix. The tests centre on the two things that make the
 * breakdown readable — shares that add to 100, and bars that stay comparable
 * when one stage dwarfs the rest — because those are what silently go wrong.
 */

import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { StageTimings, formatMs } from './StageTimings'

/** A real run, verbatim from `query_runs.trace` after the OpenRouter cutover. */
const REAL_RUN = [
  { stage: 'router', took_ms: 5916.72 },
  { stage: 'vector', took_ms: 124.97 },
  { stage: 'keyword', took_ms: 57.95 },
  { stage: 'reference', took_ms: 0.05 },
  { stage: 'catalog', took_ms: 0.02 },
  { stage: 'fusion', took_ms: 0.24 },
  { stage: 'rerank', took_ms: 7818.36 },
  { stage: 'assembly', took_ms: 18.29 },
  { stage: 'generate', took_ms: 75273.38 },
]

function rows() {
  return within(screen.getByTestId('stage-timings')).getAllByRole('row')
}

/** Nth cell of a row, asserted present so the test fails loudly on a shape change. */
function cell(row: HTMLElement, index: number): string {
  const cells = within(row).getAllByRole('cell')
  const found = cells[index]
  if (!found) throw new Error(`row has ${cells.length} cells, wanted index ${index}`)
  return found.textContent ?? ''
}

describe('formatMs', () => {
  it('keeps sub-second steps in milliseconds', () => {
    expect(formatMs(124.97)).toBe('125ms')
  })

  it('switches to seconds above a second', () => {
    expect(formatMs(75273.38)).toBe('75.3s')
  })

  it('does not round a very fast step away to nothing misleadingly', () => {
    // 0.05ms is real and should read as 0ms, not as an empty cell.
    expect(formatMs(0.05)).toBe('0ms')
  })
})

describe('StageTimings', () => {
  it('lists every step in execution order, not sorted by duration', () => {
    // Sorting by cost would be more scannable and would destroy the thing the
    // table is for: seeing where in the pipeline the time went.
    render(<StageTimings stages={REAL_RUN} />)
    const order = rows().map((row) => cell(row, 0))
    expect(order[0]).toContain('router')
    expect(order[1]).toContain('vector')
    expect(order[8]).toContain('generate')
  })

  it('shows each step its own duration', () => {
    render(<StageTimings stages={REAL_RUN} />)
    expect(screen.getByText('75.3s')).toBeInTheDocument()
    expect(screen.getByText('7.8s')).toBeInTheDocument()
    expect(screen.getByText('125ms')).toBeInTheDocument()
  })

  it('shares add up to 100 percent', () => {
    render(<StageTimings stages={REAL_RUN} />)
    const shares = rows().map((row) => parseFloat(cell(row, 2)))
    expect(shares.reduce((a, b) => a + b, 0)).toBeCloseTo(100, 0)
  })

  it('attributes the bulk of a hosted-model run to generation', () => {
    render(<StageTimings stages={REAL_RUN} />)
    const generate = rows().find((r) => r.textContent?.includes('generate'))
    expect(generate).toBeDefined()
    expect(cell(generate as HTMLElement, 2)).toMatch(/8[0-9]\.\d%/)
  })

  it('reports the measured total', () => {
    render(<StageTimings stages={REAL_RUN} />)
    expect(screen.getByText('89.2s')).toBeInTheDocument()
  })

  it('the measured sum is the end-to-end time, not a separate number', () => {
    // `trace.total_ms` is *defined* as the sum of stage times
    // (`core/trace.py: total_ms`). Showing both would imply they can disagree
    // and send a reader looking for time that does not exist.
    render(<StageTimings stages={REAL_RUN} />)
    expect(screen.getByText('89.2s')).toBeInTheDocument()
    expect(screen.getByText(/end to end/)).toBeInTheDocument()
  })

  it('explains what each step does', () => {
    render(<StageTimings stages={REAL_RUN} />)
    expect(screen.getByText(/Cross-encoder rerank/)).toBeInTheDocument()
    expect(screen.getByText(/pgvector HNSW/)).toBeInTheDocument()
  })

  it('says so plainly when a run recorded no timings', () => {
    render(<StageTimings stages={[{ stage: 'router' }]} />)
    expect(screen.getByText(/recorded no stage timings/)).toBeInTheDocument()
  })

  it('survives a run whose stages all took zero', () => {
    // Division by the slowest stage is the bar width; a zero slowest would make
    // every width NaN and render nothing at all.
    render(<StageTimings stages={[{ stage: 'fusion', took_ms: 0 }]} />)
    expect(rows()).toHaveLength(1)
    expect(screen.getByText('0.0%')).toBeInTheDocument()
  })

  it('names an unrecognised stage rather than dropping it', () => {
    render(<StageTimings stages={[{ stage: 'vector:relaxed', took_ms: 12 }]} />)
    expect(screen.getByText('vector:relaxed')).toBeInTheDocument()
  })
})
