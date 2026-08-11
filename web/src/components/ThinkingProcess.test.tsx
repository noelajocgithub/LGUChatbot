/**
 * The "Thinking Process" accordion.
 *
 * It consolidates nine pipeline steps into one row (DECISIONS 2026-08-07-01).
 * The properties that matter are the ones the flat checklist got wrong: it must
 * be visible without scrolling, it must *move* so it cannot be mistaken for a
 * frozen page, and it must not imply a position it does not know.
 */

import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ThinkingProcess, elapsedNote } from './ThinkingProcess'

const STEPS = [
  { stage: 'router', label: 'Understanding the question' },
  { stage: 'rerank', label: 'Ranking the best passages' },
  { stage: 'generate', label: 'Writing the answer' },
]

function clock(start = 0) {
  let value = start
  return { now: () => value, advance: (ms: number) => (value += ms) }
}

describe('elapsedNote', () => {
  it('says nothing for a normal wait', () => {
    expect(elapsedNote(0)).toBeNull()
    expect(elapsedNote(10)).toBeNull()
  })

  it('acknowledges an unusually long wait', () => {
    expect(elapsedNote(20)).toMatch(/longer than usual/i)
  })

  it('explains the cold start rather than only apologising', () => {
    expect(elapsedNote(45)).toMatch(/ranking model/i)
  })
})

describe('ThinkingProcess', () => {
  it('renders nothing when idle with no history', () => {
    render(<ThinkingProcess active={false} steps={[]} done={[]} />)
    expect(screen.queryByTestId('thinking-process')).not.toBeInTheDocument()
  })

  it('names the running step rather than saying "loading"', () => {
    render(<ThinkingProcess active steps={STEPS} done={['router']} />)
    expect(screen.getByTestId('thinking-toggle')).toHaveTextContent('Ranking the best passages')
  })

  it('collapses the steps by default', () => {
    // Nine checklist rows under the composer was the problem being solved.
    render(<ThinkingProcess active steps={STEPS} done={[]} />)
    expect(screen.queryByTestId('thinking-steps')).not.toBeInTheDocument()
  })

  it('expands to the full list on click', async () => {
    render(<ThinkingProcess active steps={STEPS} done={['router']} />)
    await userEvent.click(screen.getByTestId('thinking-toggle'))
    const list = screen.getByTestId('thinking-steps')
    expect(within(list).getAllByRole('listitem')).toHaveLength(3)
  })

  it('marks done, current and waiting distinctly', async () => {
    render(<ThinkingProcess active steps={STEPS} done={['router']} />)
    await userEvent.click(screen.getByTestId('thinking-toggle'))
    const items = within(screen.getByTestId('thinking-steps')).getAllByRole('listitem')
    expect(items[0]).toHaveAttribute('data-state', 'done')
    expect(items[1]).toHaveAttribute('data-state', 'current')
    expect(items[2]).toHaveAttribute('data-state', 'waiting')
  })

  it('derives the current step so a dropped event cannot light two at once', async () => {
    render(<ThinkingProcess active steps={STEPS} done={['router', 'generate']} />)
    await userEvent.click(screen.getByTestId('thinking-toggle'))
    const current = within(screen.getByTestId('thinking-steps'))
      .getAllByRole('listitem')
      .filter((i) => i.getAttribute('data-state') === 'current')
    expect(current).toHaveLength(1)
  })

  it('pulses while working and stops when finished', () => {
    const { rerender } = render(<ThinkingProcess active steps={STEPS} done={[]} />)
    expect(screen.getByTestId('thinking-pulse')).toBeInTheDocument()
    rerender(<ThinkingProcess active={false} steps={STEPS} done={['generate']} />)
    expect(screen.queryByTestId('thinking-pulse')).not.toBeInTheDocument()
  })

  it('shows no progress bar', () => {
    // Generation is ~69% of a query in one step, so a bar would race to a third
    // and freeze — which reads as hung, worse than no bar at all.
    render(<ThinkingProcess active steps={STEPS} done={['router']} />)
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
  })

  it('settles into a summary once the answer arrives', () => {
    render(
      <ThinkingProcess
        active={false}
        steps={STEPS}
        done={STEPS.map((s) => s.stage)}
        totalMs={10600}
      />,
    )
    expect(screen.getByTestId('thinking-toggle')).toHaveTextContent('3 steps')
    expect(screen.getByTestId('thinking-toggle')).toHaveTextContent('10.6s')
  })
})

describe('ThinkingProcess elapsed counter', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('counts up, which is what proves the page is alive', () => {
    const c = clock()
    render(<ThinkingProcess active steps={STEPS} done={[]} now={c.now} />)
    c.advance(3000)
    act(() => vi.advanceTimersByTime(1000))
    expect(screen.getByTestId('thinking-toggle')).toHaveTextContent('3s')
  })

  it('reads the clock rather than counting ticks', () => {
    // A background tab throttles intervals; a per-tick counter would
    // under-report exactly the wait this exists to report.
    const c = clock()
    render(<ThinkingProcess active steps={STEPS} done={[]} now={c.now} />)
    c.advance(30_000)
    act(() => vi.advanceTimersByTime(250))
    expect(screen.getByTestId('thinking-toggle')).toHaveTextContent('30s')
  })

  it('explains itself once the wait gets long', () => {
    const c = clock()
    render(<ThinkingProcess active steps={STEPS} done={[]} now={c.now} />)
    c.advance(21_000)
    act(() => vi.advanceTimersByTime(250))
    expect(screen.getByTestId('thinking-note')).toHaveTextContent(/longer than usual/i)
  })
})
