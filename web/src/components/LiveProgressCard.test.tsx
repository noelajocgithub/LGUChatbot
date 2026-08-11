/**
 * The live ingest progress card.
 *
 * The numbers must be real, and the card must be honest when they are not yet
 * known — a stalled-looking "0 / 0" is worse than saying "counting…".
 */

import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  LiveProgressCard,
  activityOf,
  isRunning,
  percentOf,
  shouldPollJobs,
} from './LiveProgressCard'
import type { JobRow } from '../lib/adminApi'

function job(overrides: Partial<JobRow> = {}): JobRow {
  return {
    id: 1,
    filename: 'Ord._6796-2022-_Code_of_General_Ordinances.md',
    state: 'embedding',
    stage_detail: 'Embedding chunk 370 of 598',
    progress: 0.62,
    items_done: 370,
    items_total: 598,
    error: null,
    document_id: 5,
    created_at: '2026-08-09T09:00:00Z',
    ...overrides,
  }
}

describe('isRunning', () => {
  it('treats every working state as running', () => {
    for (const state of ['queued', 'parsing', 'extracting_metadata', 'chunking', 'embedding']) {
      expect(isRunning(job({ state }))).toBe(true)
    }
  })

  it('treats terminal states as finished', () => {
    for (const state of ['done', 'failed', 'needs_review']) {
      expect(isRunning(job({ state }))).toBe(false)
    }
  })
})

describe('percentOf', () => {
  it('renders the fraction as a whole percent', () => {
    expect(percentOf(job({ progress: 0.62 }))).toBe(62)
  })

  it('clamps nonsense rather than rendering it', () => {
    expect(percentOf(job({ progress: 1.4 }))).toBe(100)
    expect(percentOf(job({ progress: -1 }))).toBe(0)
    expect(percentOf(job({ progress: null }))).toBe(0)
  })
})

describe('activityOf', () => {
  it('prefers the specific stage detail', () => {
    expect(activityOf(job())).toBe('Embedding chunk 370 of 598')
  })

  it('falls back to a readable state, never a raw slug', () => {
    expect(activityOf(job({ stage_detail: null, state: 'extracting_metadata' }))).toBe(
      'Extracting metadata',
    )
  })
})

describe('LiveProgressCard', () => {
  it('shows all three columns', () => {
    render(<LiveProgressCard job={job()} />)
    expect(screen.getByText('Progress')).toBeInTheDocument()
    expect(screen.getByText('Current Activity')).toBeInTheDocument()
    expect(screen.getByText('Metrics')).toBeInTheDocument()
  })

  it('shows the percentage and drives the bar width from it', () => {
    render(<LiveProgressCard job={job()} />)
    expect(screen.getByText('62%')).toBeInTheDocument()
    expect(screen.getByTestId('progress-fill')).toHaveStyle({ width: '62%' })
  })

  it('paints the bar with the four-stop gradient', () => {
    render(<LiveProgressCard job={job()} />)
    const style = screen.getByTestId('progress-fill').getAttribute('style') ?? ''
    expect(style).toContain('linear-gradient')
    for (const stop of ['#2563EB', '#DC2626', '#FACC15', '#FFFFFF']) {
      expect(style.toUpperCase()).toContain(stop)
    }
  })

  it('reports progress to assistive technology', () => {
    render(<LiveProgressCard job={job()} />)
    const bar = screen.getByRole('progressbar')
    expect(bar).toHaveAttribute('aria-valuenow', '62')
    expect(bar).toHaveAttribute('aria-valuemax', '100')
  })

  it('shows the current activity', () => {
    render(<LiveProgressCard job={job()} />)
    expect(screen.getByTestId('progress-activity')).toHaveTextContent('Embedding chunk 370 of 598')
  })

  it('shows the item counts', () => {
    render(<LiveProgressCard job={job()} />)
    expect(screen.getByTestId('progress-metrics')).toHaveTextContent('370 / 598')
    expect(screen.getByTestId('progress-metrics')).toHaveTextContent('chunks embedded')
  })

  it('says "counting" rather than showing 0 / 0 before the total is known', () => {
    // Parsing happens before anything has been counted. "0 / 0" would read as
    // a job that is stuck rather than one that has not started counting.
    render(
      <LiveProgressCard job={job({ items_done: null, items_total: null, state: 'parsing' })} />,
    )
    expect(screen.getByTestId('progress-metrics')).toHaveTextContent(/counting/i)
    expect(screen.getByTestId('progress-metrics')).not.toHaveTextContent('0 / 0')
  })

  it('names the file being ingested', () => {
    render(<LiveProgressCard job={job()} />)
    expect(screen.getByTestId('live-progress')).toHaveTextContent('Ord._6796-2022')
  })

  it('stops animating once the job is finished', () => {
    render(<LiveProgressCard job={job({ state: 'done', progress: 1 })} />)
    expect(screen.getByTestId('progress-fill').className).not.toContain('animate-pulse')
    expect(screen.getByText('100%')).toBeInTheDocument()
  })

  it('surfaces a failure instead of a silent stall at some percentage', () => {
    render(
      <LiveProgressCard job={job({ state: 'failed', error: 'embedding failed at chunk 12' })} />,
    )
    expect(screen.getByTestId('progress-error')).toHaveTextContent('embedding failed at chunk 12')
  })
})

describe('shouldPollJobs', () => {
  it('polls while an upload is in flight even though no job is visible yet', () => {
    // The regression. Deciding from the data alone meant polling never started
    // at the one moment it had to: the cached list is empty when the upload
    // begins, so the running job was never seen and the card sat on
    // "Starting…" for the whole ingest.
    expect(shouldPollJobs(true, [])).toBe(true)
  })

  it('keeps polling once a running job appears', () => {
    expect(shouldPollJobs(false, [job({ state: 'embedding' })])).toBe(true)
  })

  it('keeps polling after the request returns, while the job finishes', () => {
    // The upload POST can return before the job row reaches a terminal state.
    expect(shouldPollJobs(false, [job({ state: 'chunking' })])).toBe(true)
  })

  it('stops once nothing is running', () => {
    expect(shouldPollJobs(false, [job({ state: 'done' })])).toBe(false)
    expect(shouldPollJobs(false, [])).toBe(false)
  })
})
