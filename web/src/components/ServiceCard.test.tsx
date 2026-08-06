import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ServiceCard } from './ServiceCard'
import { catalogSource, lapsedCatalogSource } from '../mocks/fixtures'

/** §9.4: "Structured data deserves structured presentation", not a paragraph. */
describe('ServiceCard', () => {
  it('shows the service name as the heading', () => {
    render(<ServiceCard source={catalogSource} />)
    expect(screen.getByTestId('service-card-C1')).toHaveTextContent('New Business Permit')
  })

  it('shows the citation label', () => {
    render(<ServiceCard source={catalogSource} />)
    expect(screen.getByTestId('service-card-C1')).toHaveTextContent('C1')
  })

  it('puts the fee, office and processing time in their own slots', () => {
    render(<ServiceCard source={catalogSource} />)
    for (const key of ['fee', 'office', 'processing_time']) {
      expect(screen.getByTestId(`field-${key}`)).toBeInTheDocument()
    }
    expect(screen.getByTestId('service-card-C1')).toHaveTextContent('PHP 1,200.00')
  })

  it('orders fields the way a citizen asks about them', () => {
    render(<ServiceCard source={catalogSource} />)
    const labels = screen.getAllByText(/Office|Fee|Processing Time|Requirements/)
    const text = labels.map((l) => l.textContent).join('|')
    expect(text.indexOf('Office')).toBeLessThan(text.indexOf('Requirements'))
  })

  it('renders semicolon-separated requirements as a list', () => {
    render(<ServiceCard source={catalogSource} />)
    const card = screen.getByTestId('service-card-C1')
    const items = within(card).getAllByRole('listitem')
    expect(items).toHaveLength(3)
    expect(items[0]).toHaveTextContent('DTI registration')
  })

  it('marks a currently valid service active', () => {
    render(<ServiceCard source={catalogSource} />)
    expect(screen.getByTestId('status-badge')).toHaveTextContent('ACTIVE')
  })

  it('marks a lapsed service with its end date', () => {
    render(<ServiceCard source={lapsedCatalogSource} />)
    expect(screen.getByTestId('status-badge')).toHaveTextContent('EXPIRED · 2023-12-31')
  })

  it('names the dataset it came from', () => {
    render(<ServiceCard source={catalogSource} />)
    expect(screen.getByTestId('service-card-C1')).toHaveTextContent("Citizen's Charter")
  })

  it('does not repeat the name as a field row', () => {
    render(<ServiceCard source={catalogSource} />)
    expect(screen.queryByTestId('field-name')).not.toBeInTheDocument()
  })

  it('handles a row with no data at all', () => {
    render(<ServiceCard source={{ ...catalogSource, data: null }} />)
    expect(screen.getByTestId('service-card-C1')).toBeInTheDocument()
  })

  it('skips empty values', () => {
    render(<ServiceCard source={{ ...catalogSource, data: { name: 'X', fee: '' } }} />)
    expect(screen.queryByTestId('field-fee')).not.toBeInTheDocument()
  })
})
