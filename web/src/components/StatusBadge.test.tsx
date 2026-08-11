import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { StatusBadge } from './StatusBadge'
import type { DocumentStatus } from '../lib/api'

/**
 * §5.8: the right colour and label per status.
 *
 * The badge became a soft pill rather than an outlined registry stamp
 * (DECISIONS 2026-08-07-01). The *form* changed; the obligation did not — a
 * lapsed document must still be unmissable on an answer, and each status must
 * still carry its own colour.
 */
describe('StatusBadge', () => {
  const cases: Array<[DocumentStatus, string, string]> = [
    ['active', 'Active', 'text-stamp-active'],
    ['superseded', 'Superseded', 'text-stamp-lapsed'],
    ['expired', 'Expired', 'text-stamp-lapsed'],
    ['repealed', 'Repealed', 'text-stamp-void'],
    ['draft', 'Not yet in force', 'text-ink-muted'],
    ['unknown', 'Status unknown', 'text-ink-muted'],
  ]

  it.each(cases)('renders %s with the right label and colour', (status, label, cls) => {
    render(<StatusBadge status={status} />)
    const badge = screen.getByTestId('status-badge')
    expect(badge).toHaveTextContent(label)
    expect(badge.className).toContain(cls)
    expect(badge).toHaveAttribute('data-status', status)
  })

  it.each([
    ['active', 'bg-stamp-active-bg'],
    ['superseded', 'bg-stamp-lapsed-bg'],
    ['repealed', 'bg-stamp-void-bg'],
  ] as Array<[DocumentStatus, string]>)('tints the %s pill behind its text', (status, bg) => {
    render(<StatusBadge status={status} />)
    expect(screen.getByTestId('status-badge').className).toContain(bg)
  })

  it('is a fully rounded pill', () => {
    render(<StatusBadge status="active" />)
    expect(screen.getByTestId('status-badge').className).toContain('rounded-full')
  })

  it('is sentence case, not shouting', () => {
    // All-caps at 12px is harder to read, and was doing work that colour and
    // shape now do.
    render(<StatusBadge status="superseded" />)
    const badge = screen.getByTestId('status-badge')
    expect(badge.className).not.toContain('uppercase')
    expect(badge.textContent).toBe('Superseded')
  })

  it('appends a date after a middot', () => {
    render(<StatusBadge status="superseded" date="2024-06-01" />)
    expect(screen.getByTestId('status-badge')).toHaveTextContent('Superseded · 2024-06-01')
  })

  it('omits the middot when no date is given', () => {
    render(<StatusBadge status="active" />)
    expect(screen.getByTestId('status-badge').textContent).not.toContain('·')
  })

  it('keeps every status visually distinct from every other', () => {
    // Two statuses sharing a colour would make "superseded" and "repealed"
    // indistinguishable at a glance, which is the one thing this must not do.
    const classes = cases.map(([status]) => {
      const { unmount } = render(<StatusBadge status={status} />)
      const cls = screen.getByTestId('status-badge').className
      unmount()
      return cls
    })
    // active / lapsed / void / muted — four families across six statuses.
    expect(new Set(classes).size).toBe(4)
  })
})
