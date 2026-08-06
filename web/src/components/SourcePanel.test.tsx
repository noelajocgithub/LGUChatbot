import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { SourcePanel } from './SourcePanel'
import { activeSource, approximateSource, supersededSource } from '../mocks/fixtures'

describe('SourcePanel', () => {
  it('renders nothing without a source', () => {
    const { container } = render(<SourcePanel source={null} onClose={() => {}} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('shows the title, reference, status and exact text', () => {
    render(<SourcePanel source={activeSource} onClose={() => {}} />)
    const panel = screen.getByTestId('source-panel')
    expect(panel).toHaveTextContent('An Ordinance on Business Permits')
    expect(panel).toHaveTextContent('6815-2023')
    expect(panel).toHaveTextContent('five hundred pesos')
    expect(screen.getByTestId('status-badge')).toHaveTextContent('ACTIVE')
  })

  it('shows the section path', () => {
    render(<SourcePanel source={activeSource} onClose={() => {}} />)
    expect(screen.getByTestId('source-panel')).toHaveTextContent(
      'CHAPTER I > ARTICLE I > Section 12',
    )
  })

  it('explains an approximate date rather than just marking it', () => {
    render(<SourcePanel source={approximateSource} onClose={() => {}} />)
    expect(screen.getByTestId('source-panel')).toHaveTextContent(
      /or later — the document states an offset from publication/,
    )
  })

  it('shows a superseded status prominently', () => {
    render(<SourcePanel source={supersededSource} onClose={() => {}} />)
    expect(screen.getByTestId('status-badge')).toHaveTextContent('SUPERSEDED')
  })

  it('is a labelled dialog', () => {
    render(<SourcePanel source={activeSource} onClose={() => {}} />)
    expect(screen.getByRole('dialog', { name: 'Source S1' })).toBeInTheDocument()
  })

  it('closes', async () => {
    const onClose = vi.fn()
    render(<SourcePanel source={activeSource} onClose={onClose} />)
    await userEvent.click(screen.getByLabelText('Close source'))
    expect(onClose).toHaveBeenCalled()
  })
})
