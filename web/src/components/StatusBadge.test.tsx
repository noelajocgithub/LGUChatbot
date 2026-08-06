import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { StatusBadge } from './StatusBadge'
import type { DocumentStatus } from '../lib/api'

/** §5.8: the right colour and label per status; the rail's credibility rests on it. */
describe('StatusBadge', () => {
  const cases: Array<[DocumentStatus, string, string]> = [
    ['active', 'ACTIVE', 'text-stamp-active'],
    ['superseded', 'SUPERSEDED', 'text-stamp-lapsed'],
    ['expired', 'EXPIRED', 'text-stamp-lapsed'],
    ['repealed', 'REPEALED', 'text-stamp-void'],
    ['draft', 'NOT YET IN FORCE', 'text-ink-muted'],
    ['unknown', 'STATUS UNKNOWN', 'text-ink-muted'],
  ]

  it.each(cases)('renders %s with the right label and colour', (status, label, cls) => {
    render(<StatusBadge status={status} />)
    const badge = screen.getByTestId('status-badge')
    expect(badge).toHaveTextContent(label)
    expect(badge.className).toContain(cls)
    expect(badge).toHaveAttribute('data-status', status)
  })

  it('appends a date after a middot', () => {
    render(<StatusBadge status="superseded" date="2024-06-01" />)
    expect(screen.getByTestId('status-badge')).toHaveTextContent('SUPERSEDED · 2024-06-01')
  })

  it('omits the middot when no date is given', () => {
    render(<StatusBadge status="active" />)
    expect(screen.getByTestId('status-badge').textContent).not.toContain('·')
  })

  it('uses monospace uppercase, reading as a registry stamp', () => {
    render(<StatusBadge status="active" />)
    const badge = screen.getByTestId('status-badge')
    expect(badge.className).toContain('font-mono')
    expect(badge.className).toContain('uppercase')
  })
})
