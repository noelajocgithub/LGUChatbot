import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { CatalogColumn, type CatalogRowSummary } from './CatalogColumn'

const rows: CatalogRowSummary[] = [
  {
    catalog_row_id: 7,
    rank: 1,
    score: 0.0912,
    dataset: "Citizen's Charter",
    data: { service_name: 'New Business Permit', office: 'BPLO' },
    match: 'fts',
    preview: 'New Business Permit | Business | BPLO',
  },
  {
    catalog_row_id: 9,
    rank: 2,
    score: 0.0431,
    dataset: "Citizen's Charter",
    data: { service_name: 'Solid Waste Hauling Accreditation' },
    match: 'trigram',
    preview: 'Solid Waste Hauling Accreditation',
  },
]

describe('CatalogColumn', () => {
  it('states that the catalog bypasses fusion and rerank', () => {
    // §9.4. The inspector is where an operator forms their mental model of the
    // pipeline, so the bypass has to be written down, not inferred.
    render(<CatalogColumn rows={rows} ran />)
    expect(screen.getByTestId('catalog-bypass-note')).toHaveTextContent(
      'bypasses fusion and rerank',
    )
  })

  it('labels rows on the C counter, matching the answer citations', () => {
    render(<CatalogColumn rows={rows} ran />)
    expect(screen.getByTestId('catalog-row-7')).toHaveTextContent('C1')
    expect(screen.getByTestId('catalog-row-9')).toHaveTextContent('C2')
  })

  it('names the service rather than the raw search text', () => {
    render(<CatalogColumn rows={rows} ran />)
    expect(screen.getByTestId('catalog-row-7')).toHaveTextContent('New Business Permit')
  })

  it('distinguishes an exact match from a fuzzy one', () => {
    render(<CatalogColumn rows={rows} ran />)
    expect(screen.getByTestId('catalog-row-7')).toHaveTextContent('fts')
    expect(screen.getByTestId('catalog-row-9')).toHaveTextContent('trigram')
  })

  it('surfaces a dropped router filter', () => {
    // The failure that returned zero rows against nine text matches. If it
    // happens again the operator should see it here, not deduce it.
    render(
      <CatalogColumn
        rows={[{ ...rows[0]!, filters_relaxed: { category: 'business permit' } }]}
        ran
      />,
    )
    expect(screen.getByTestId('catalog-relaxed')).toHaveTextContent('business permit')
    expect(screen.getByTestId('catalog-relaxed')).toHaveTextContent('matched nothing')
  })

  it('separates "ran and found nothing" from "was not consulted"', () => {
    const { rerender } = render(<CatalogColumn rows={[]} ran />)
    expect(screen.getByTestId('catalog-column')).toHaveTextContent('matched no service row')

    rerender(<CatalogColumn rows={[]} ran={false} />)
    expect(screen.getByTestId('catalog-column')).toHaveTextContent('Not consulted')
  })

  it('shows the stage notes when nothing matched', () => {
    render(<CatalogColumn rows={[]} ran notes={['no active dataset']} />)
    expect(screen.getByTestId('catalog-column')).toHaveTextContent('no active dataset')
  })

  it('does not render an RRF score column', () => {
    // A fusion score here would imply the row was ranked against chunks.
    render(<CatalogColumn rows={rows} ran />)
    expect(screen.queryByRole('columnheader', { name: 'RRF' })).not.toBeInTheDocument()
  })
})
