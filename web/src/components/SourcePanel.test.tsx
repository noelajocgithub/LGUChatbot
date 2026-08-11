/**
 * "Referenced Ordinances & Sources" — the collapsible right panel.
 *
 * It replaced both the modal slide-over and the provenance rail
 * (DECISIONS 2026-08-07-01), so these tests carry the rail's obligations
 * forward: a reader must still be able to see that a cited ordinance is lapsed,
 * and must still get the exact section text rather than a summary of it.
 */

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { SourcePanel } from './SourcePanel'
import { activeSource, approximateSource, supersededSource } from '../mocks/fixtures'

function open(sources = [activeSource], props = {}) {
  return render(<SourcePanel open sources={sources} onClose={() => {}} {...props} />)
}

describe('SourcePanel', () => {
  it('is titled as the operator asked', () => {
    open()
    expect(screen.getByRole('heading', { name: /Referenced Ordinances & Sources/i })).toBeVisible()
  })

  it('stays mounted but off-screen when closed, so it can animate', () => {
    // Unmounting would make the slide transition impossible and would drop
    // scroll position every time it reopened.
    render(<SourcePanel open={false} sources={[activeSource]} onClose={() => {}} />)
    const panel = screen.getByTestId('source-panel')
    expect(panel).toHaveAttribute('aria-hidden', 'true')
    expect(panel.className).toContain('translate-x-full')
  })

  it('shows the reference, title, section path and exact text', () => {
    open()
    const panel = screen.getByTestId('source-panel')
    expect(panel).toHaveTextContent('6815-2023')
    expect(panel).toHaveTextContent('An Ordinance on Business Permits')
    expect(panel).toHaveTextContent('five hundred pesos')
  })

  it('shows status as a pill, not a debug stamp', () => {
    open()
    expect(screen.getByTestId('status-badge')).toHaveTextContent('Active')
  })

  it('marks a superseded source unmissably', () => {
    // The provenance rail existed for exactly this. Losing it must not lose
    // the warning.
    open([supersededSource])
    expect(screen.getByTestId('status-badge')).toHaveTextContent('Superseded')
  })

  it('explains an approximate date rather than just marking it', () => {
    open([approximateSource])
    expect(screen.getByTestId('source-panel')).toHaveTextContent(/or later/i)
  })

  it('lists every cited document, not only the one clicked', () => {
    open([activeSource, supersededSource])
    expect(screen.getAllByTestId(/^panel-source-/)).toHaveLength(2)
  })

  it('highlights the source the reader clicked through from', () => {
    open([activeSource, supersededSource], { focusedLabel: supersededSource.label })
    expect(screen.getByTestId(`panel-source-${supersededSource.label}`)).toHaveAttribute(
      'data-focused',
      'true',
    )
    expect(screen.getByTestId(`panel-source-${activeSource.label}`)).not.toHaveAttribute(
      'data-focused',
    )
  })

  it('is a labelled region, deliberately not a modal dialog', () => {
    // `aria-modal` traps focus and dims the page. The point of this panel is to
    // read the answer *and* its sources at once, so it must not be a dialog.
    open()
    const panel = screen.getByTestId('source-panel')
    expect(panel.tagName).toBe('ASIDE')
    expect(panel).not.toHaveAttribute('aria-modal')
  })

  it('counts what it is showing', () => {
    open([activeSource, supersededSource])
    expect(screen.getByTestId('source-panel')).toHaveTextContent('2 documents cited')
  })

  it('keeps catalog rows out — they render as their own cards', () => {
    const catalog = { ...activeSource, label: 'C1', source_kind: 'catalog' as const }
    open([activeSource, catalog])
    expect(screen.queryByTestId('panel-source-C1')).not.toBeInTheDocument()
  })

  it('says so plainly when an answer cited no documents', () => {
    open([])
    expect(screen.getByTestId('source-panel')).toHaveTextContent(/no document sources/i)
  })

  it('closes on the button', async () => {
    const onClose = vi.fn()
    render(<SourcePanel open sources={[activeSource]} onClose={onClose} />)
    await userEvent.click(screen.getByRole('button', { name: /close sources/i }))
    expect(onClose).toHaveBeenCalled()
  })

  it('closes on Escape', async () => {
    const onClose = vi.fn()
    render(<SourcePanel open sources={[activeSource]} onClose={onClose} />)
    await userEvent.keyboard('{Escape}')
    expect(onClose).toHaveBeenCalled()
  })

  it('does not hijack Escape while closed', async () => {
    const onClose = vi.fn()
    render(<SourcePanel open={false} sources={[activeSource]} onClose={onClose} />)
    await userEvent.keyboard('{Escape}')
    expect(onClose).not.toHaveBeenCalled()
  })

  it('renders the source text verbatim, never truncated', () => {
    // A reader checking a claim needs the provision, not a preview of it.
    open()
    const entry = screen.getByTestId(`panel-source-${activeSource.label}`)
    expect(within(entry).getByText(activeSource.text)).toBeInTheDocument()
  })
})
