import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ProvenanceRail } from './ProvenanceRail'
import { activeSource, approximateSource, supersededSource } from '../mocks/fixtures'

/**
 * §11.4: the signature element. It has dedicated tests because a lapsed source
 * visible on the rail is the fastest way for a reader to distrust an answer
 * appropriately — which is the whole reason the rail exists.
 */
describe('ProvenanceRail', () => {
  it('renders nothing when there are no sources', () => {
    const { container } = render(<ProvenanceRail sources={[]} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('shows the monospace source id and reference number', () => {
    render(<ProvenanceRail sources={[activeSource]} />)
    const stamp = screen.getByTestId('rail-stamp-S1')
    expect(stamp).toHaveTextContent('S1')
    expect(stamp).toHaveTextContent('6815-2023')
  })

  it('shows a status mark for every source', () => {
    render(<ProvenanceRail sources={[activeSource, supersededSource]} />)
    expect(screen.getAllByTestId('status-badge')).toHaveLength(2)
  })

  it('a lapsed source shows its status and date', () => {
    render(<ProvenanceRail sources={[supersededSource]} />)
    expect(screen.getByTestId('status-badge')).toHaveTextContent('SUPERSEDED · 2010-06-25')
  })

  it('an active source shows no date on the stamp', () => {
    render(<ProvenanceRail sources={[activeSource]} />)
    expect(screen.getByTestId('status-badge').textContent).not.toContain('·')
  })

  it('flags an approximate effective date', () => {
    // DECISIONS 2026-08-04-06: the caveat must survive to the rail.
    render(<ProvenanceRail sources={[approximateSource]} />)
    expect(screen.getByTestId('rail-approx-S3')).toHaveTextContent('approximate')
  })

  it('does not flag an exact effective date', () => {
    render(<ProvenanceRail sources={[activeSource]} />)
    expect(screen.queryByTestId('rail-approx-S1')).not.toBeInTheDocument()
  })

  it('marks the stamps of a hovered claim as active', () => {
    render(
      <ProvenanceRail sources={[activeSource, supersededSource]} activeLabels={new Set(['S1'])} />,
    )
    expect(screen.getByTestId('rail-stamp-S1')).toHaveAttribute('data-active', 'true')
    expect(screen.getByTestId('rail-stamp-S2')).toHaveAttribute('data-active', 'false')
  })

  it('reports hover so the answer can highlight matching claims', async () => {
    const onHover = vi.fn()
    render(<ProvenanceRail sources={[activeSource]} onHoverSource={onHover} />)
    await userEvent.hover(screen.getByTestId('rail-stamp-S1'))
    expect(onHover).toHaveBeenCalledWith('S1')
  })

  it('opens the source when a stamp is clicked', async () => {
    const onSelect = vi.fn()
    render(<ProvenanceRail sources={[activeSource]} onSelectSource={onSelect} />)
    await userEvent.click(screen.getByTestId('rail-stamp-S1'))
    expect(onSelect).toHaveBeenCalledWith(activeSource)
  })

  it('is reachable by keyboard', async () => {
    const onHover = vi.fn()
    render(<ProvenanceRail sources={[activeSource]} onHoverSource={onHover} />)
    await userEvent.tab()
    expect(screen.getByTestId('rail-stamp-S1')).toHaveFocus()
    expect(onHover).toHaveBeenCalledWith('S1')
  })

  it('is labelled as a sources region', () => {
    render(<ProvenanceRail sources={[activeSource]} />)
    expect(screen.getByRole('complementary', { name: 'Sources' })).toBeInTheDocument()
  })
})
