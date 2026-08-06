import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { FusionColumn } from './FusionColumn'
import type { RerankRow } from './RerankInspector'

const RETRIEVERS = ['vector', 'keyword', 'reference']

const rows: RerankRow[] = [
  {
    chunk_id: 1,
    rank: 1,
    score: 0.9,
    fusion_score: 0.0331,
    reference_no: '6815-2023',
    fusion_ranks: { vector: 2, keyword: 1 },
  },
  {
    chunk_id: 2,
    rank: 2,
    score: 0.8,
    fusion_score: 0.0164,
    reference_no: '7095-2024',
    fusion_ranks: { vector: 1 },
  },
  {
    chunk_id: 3,
    rank: 3,
    score: 0.7,
    fusion_score: 0.0161,
    reference_no: '3623-2010',
    fusion_ranks: { keyword: 2 },
  },
]

describe('FusionColumn', () => {
  it('shows each candidate rank per retriever', () => {
    render(<FusionColumn rows={rows} retrievers={RETRIEVERS} />)
    expect(screen.getByTestId('fusion-1-vector')).toHaveTextContent('2')
    expect(screen.getByTestId('fusion-1-keyword')).toHaveTextContent('1')
  })

  it('dashes the retrievers that did not find a candidate', () => {
    render(<FusionColumn rows={rows} retrievers={RETRIEVERS} />)
    expect(screen.getByTestId('fusion-2-keyword')).toHaveTextContent('—')
    expect(screen.getByTestId('fusion-1-reference')).toHaveTextContent('—')
  })

  it('records how many retrievers found each candidate', () => {
    // The signal an operator tuning weights is actually looking for.
    render(<FusionColumn rows={rows} retrievers={RETRIEVERS} />)
    expect(screen.getByTestId('fusion-row-1')).toHaveAttribute('data-found-by', '2')
    expect(screen.getByTestId('fusion-row-2')).toHaveAttribute('data-found-by', '1')
  })

  it('shows the RRF score', () => {
    render(<FusionColumn rows={rows} retrievers={RETRIEVERS} />)
    expect(screen.getByTestId('fusion-row-1')).toHaveTextContent('0.03310')
  })

  it('names the retrievers that actually contributed', () => {
    render(<FusionColumn rows={rows} retrievers={RETRIEVERS} />)
    expect(screen.getByTestId('fusion-column')).toHaveTextContent(
      'weighted RRF over vector, keyword',
    )
  })

  it('says so plainly when fusion was degenerate', () => {
    const single: RerankRow[] = [{ ...rows[0]!, fusion_ranks: { vector: 1 } }]
    render(<FusionColumn rows={single} retrievers={RETRIEVERS} />)
    expect(screen.getByTestId('fusion-column')).toHaveTextContent('only vector contributed')
  })

  it('renders with no rows at all', () => {
    render(<FusionColumn rows={[]} retrievers={RETRIEVERS} />)
    expect(screen.getByTestId('fusion-column')).toBeInTheDocument()
  })

  it('shows a column per retriever', () => {
    render(<FusionColumn rows={rows} retrievers={RETRIEVERS} />)
    for (const name of RETRIEVERS) {
      expect(screen.getByRole('columnheader', { name })).toBeInTheDocument()
    }
  })
})
