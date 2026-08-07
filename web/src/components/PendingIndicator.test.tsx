/**
 * The pending indicator.
 *
 * This exists because of a real report — "why can I not chat at the user
 * account" — against a system that was working and answering in ~10s. The old
 * indicator was a line in the transcript, below the fold on a short window, so
 * the only visible signal was the input greying out. These tests pin the two
 * properties that made it useless: it must be visible, and it must move.
 */

import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { PendingIndicator, elapsedNote } from './PendingIndicator'

const STEPS = [
  { stage: 'router', label: 'Understanding the question' },
  { stage: 'rerank', label: 'Ranking the best passages' },
  { stage: 'generate', label: 'Writing the answer' },
]

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

/** Drive the clock the component reads, not just the timer that samples it. */
function clock(start = 0) {
  let value = start
  return { now: () => value, advance: (ms: number) => (value += ms) }
}

function tick(ms: number) {
  act(() => {
    vi.advanceTimersByTime(ms)
  })
}

describe('elapsedNote', () => {
  it('says nothing for a normal wait', () => {
    // Median query is ~10.6s; commenting on that would be noise.
    expect(elapsedNote(0)).toBeNull()
    expect(elapsedNote(10)).toBeNull()
  })

  it('acknowledges an unusually long wait', () => {
    expect(elapsedNote(20)).toMatch(/longer than usual/i)
  })

  it('explains the cold-start case rather than just apologising', () => {
    // A minute of silence needs a *reason*, and this one has a real one.
    expect(elapsedNote(45)).toMatch(/ranking model/i)
  })
})

describe('PendingIndicator', () => {
  it('renders nothing when idle', () => {
    render(<PendingIndicator active={false} />)
    expect(screen.queryByTestId('pending-indicator')).not.toBeInTheDocument()
  })

  it('appears as soon as a question is in flight', () => {
    render(<PendingIndicator active />)
    expect(screen.getByTestId('pending-indicator')).toBeInTheDocument()
    expect(screen.getByText(/searching the record/i)).toBeInTheDocument()
  })

  it('counts up, which is the part that proves the page is alive', () => {
    const c = clock()
    render(<PendingIndicator active now={c.now} />)
    expect(screen.getByText('0s')).toBeInTheDocument()
    c.advance(3000)
    tick(1000)
    expect(screen.getByText('3s')).toBeInTheDocument()
  })

  it('reads elapsed time from the clock, not from how often it ticked', () => {
    // A background tab throttles intervals. Incrementing a counter per tick
    // would under-report exactly the wait this component exists to report.
    const c = clock()
    render(<PendingIndicator active now={c.now} />)
    c.advance(30_000)
    tick(250)
    expect(screen.getByText('30s')).toBeInTheDocument()
  })

  it('explains itself once the wait gets long', () => {
    const c = clock()
    render(<PendingIndicator active now={c.now} />)
    c.advance(21_000)
    tick(250)
    expect(screen.getByText(/longer than usual/i)).toBeInTheDocument()
  })

  it('resets between questions rather than carrying the last one forward', () => {
    const c = clock()
    const { rerender } = render(<PendingIndicator active now={c.now} />)
    c.advance(5000)
    tick(250)
    expect(screen.getByText('5s')).toBeInTheDocument()
    rerender(<PendingIndicator active={false} now={c.now} />)
    rerender(<PendingIndicator active now={c.now} />)
    expect(screen.getByText('0s')).toBeInTheDocument()
  })

  it('announces itself to assistive technology', () => {
    // A sighted user sees the number move; a screen-reader user gets nothing
    // at all without this, which is the same failure in a different form.
    render(<PendingIndicator active />)
    const status = screen.getByRole('status')
    expect(status).toHaveAttribute('aria-live', 'polite')
  })

  it('stops its timer when the answer arrives', () => {
    const c = clock()
    const { rerender } = render(<PendingIndicator active now={c.now} />)
    rerender(<PendingIndicator active={false} now={c.now} />)
    c.advance(10_000)
    tick(1000)
    expect(screen.queryByTestId('pending-indicator')).not.toBeInTheDocument()
  })

  it('shows the whole step list up front, not one item at a time', () => {
    // A list that grows gives no sense of how much is left, which is most of
    // what someone waiting wants to know.
    render(<PendingIndicator active steps={STEPS} />)
    const items = screen.getAllByRole('listitem')
    expect(items.map((i) => i.textContent)).toEqual([
      'Understanding the question',
      'Ranking the best passages',
      'Writing the answer',
    ])
  })

  it('marks completed steps and lights the one now running', () => {
    render(<PendingIndicator active steps={STEPS} done={['router']} />)
    const items = screen.getAllByRole('listitem')
    expect(items[0]).toHaveAttribute('data-state', 'done')
    expect(items[1]).toHaveAttribute('data-state', 'current')
    expect(items[2]).toHaveAttribute('data-state', 'waiting')
  })

  it('names the running step in the headline, not a generic message', () => {
    render(<PendingIndicator active steps={STEPS} done={['router', 'rerank']} />)
    expect(screen.getByRole('status')).toHaveTextContent('Writing the answer…')
  })

  it('derives the current step so a dropped event cannot light two at once', () => {
    // `done` arrives out of order or with a gap: the first unfinished step is
    // still unambiguous, because it is computed rather than tracked.
    render(<PendingIndicator active steps={STEPS} done={['router', 'generate']} />)
    const current = screen
      .getAllByRole('listitem')
      .filter((i) => i.getAttribute('data-state') === 'current')
    expect(current).toHaveLength(1)
    expect(current[0]).toHaveTextContent('Ranking the best passages')
  })

  it('falls back to the plain counter when no steps are supplied', () => {
    // The blocking endpoint sends none; the indicator must still work.
    render(<PendingIndicator active />)
    expect(screen.queryByTestId('pending-steps')).not.toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent(/searching the record/i)
  })
})
