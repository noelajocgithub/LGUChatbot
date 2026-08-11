/**
 * Inline citations with hover tooltips.
 *
 * These replaced the provenance rail's hover-linking (DECISIONS 2026-08-07-01).
 * The rail's real job was making a lapsed source impossible to miss, so the
 * tests below care much more about that than about the tooltip's prettiness.
 */

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { CitationChip } from './CitationChip'
import { activeSource, supersededSource } from '../mocks/fixtures'

describe('CitationChip', () => {
  it('renders the label inline', () => {
    render(<CitationChip label="S1" source={activeSource} />)
    expect(screen.getByTestId('citation-S1')).toHaveTextContent('S1')
  })

  it('shows no tooltip until asked', () => {
    render(<CitationChip label="S1" source={activeSource} />)
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
  })

  it('opens a tooltip on hover with the ordinance and status', async () => {
    render(<CitationChip label="S1" source={activeSource} />)
    await userEvent.hover(screen.getByTestId('citation-S1'))
    const tip = await screen.findByRole('tooltip')
    expect(tip).toHaveTextContent('6815-2023')
    expect(tip).toHaveTextContent('An Ordinance on Business Permits')
    expect(within(tip).getByTestId('status-badge')).toHaveTextContent('Active')
  })

  it('opens on keyboard focus too', async () => {
    // A tooltip that only answers to a mouse is invisible to a keyboard user.
    render(<CitationChip label="S1" source={activeSource} />)
    await userEvent.tab()
    expect(await screen.findByRole('tooltip')).toBeVisible()
  })

  it('closes on Escape', async () => {
    render(<CitationChip label="S1" source={activeSource} />)
    await userEvent.tab()
    await screen.findByRole('tooltip')
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
  })

  it('describes the citation rather than relabelling it', async () => {
    // `aria-describedby`, not `aria-label`: the chip is "S1" and the tooltip is
    // its description. Relabelling would lose the reference the answer uses.
    render(<CitationChip label="S1" source={activeSource} />)
    const chip = screen.getByTestId('citation-S1')
    await userEvent.hover(chip)
    const tip = await screen.findByRole('tooltip')
    expect(chip).toHaveAttribute('aria-describedby', tip.id)
  })

  it('marks a lapsed source on the chip itself, without hovering', () => {
    // This is the provenance rail's obligation, carried forward: a reader must
    // see that a cited ordinance is superseded while simply reading the answer.
    render(<CitationChip label="S2" source={supersededSource} />)
    expect(screen.getByTestId('citation-S2')).toHaveAttribute('data-lapsed', 'true')
  })

  it('does not mark an active source as lapsed', () => {
    render(<CitationChip label="S1" source={activeSource} />)
    expect(screen.getByTestId('citation-S1')).not.toHaveAttribute('data-lapsed')
  })

  it('opens the panel on click', async () => {
    const onSelect = vi.fn()
    render(<CitationChip label="S1" source={activeSource} onSelect={onSelect} />)
    await userEvent.click(screen.getByTestId('citation-S1'))
    expect(onSelect).toHaveBeenCalledWith(activeSource)
  })

  it('survives a citation whose source is missing', async () => {
    // The guard can drop a claim's source; the chip must not crash the answer.
    render(<CitationChip label="S9" />)
    await userEvent.hover(screen.getByTestId('citation-S9'))
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
  })
})
