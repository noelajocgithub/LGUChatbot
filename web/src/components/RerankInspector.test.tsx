import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { RerankInspector, type RerankRow } from './RerankInspector'

const before: RerankRow[] = [
  {
    chunk_id: 1,
    rank: 1,
    score: 0.9,
    fusion_score: 0.0164,
    reference_no: '3623-2010',
  },
  {
    chunk_id: 2,
    rank: 2,
    score: 0.8,
    fusion_score: 0.0161,
    reference_no: '6815-2023',
  },
  {
    chunk_id: 3,
    rank: 3,
    score: 0.7,
    fusion_score: 0.0159,
    reference_no: '7095-2024',
  },
]
const after: RerankRow[] = [
  {
    chunk_id: 2,
    rank: 1,
    score: 0.8,
    fusion_score: 0.0161,
    rerank_score: 0.99,
    reference_no: '6815-2023',
  },
  {
    chunk_id: 1,
    rank: 2,
    score: 0.9,
    fusion_score: 0.0164,
    rerank_score: 0.42,
    reference_no: '3623-2010',
  },
]

describe('RerankInspector', () => {
  it('shows the counts in and out', () => {
    render(<RerankInspector before={before} after={after} reranker="CrossEncoderReranker" />)
    const panel = screen.getByTestId('rerank-inspector')
    expect(panel).toHaveTextContent('In — 3')
    expect(panel).toHaveTextContent('Out — 2')
  })

  it('marks survivors and casualties', () => {
    render(<RerankInspector before={before} after={after} reranker="CrossEncoderReranker" />)
    expect(screen.getByTestId('rerank-in-2')).toHaveAttribute('data-survived', 'true')
    expect(screen.getByTestId('rerank-in-3')).toHaveAttribute('data-survived', 'false')
  })

  it('shows rank movement for survivors', () => {
    render(<RerankInspector before={before} after={after} reranker="CrossEncoderReranker" />)
    // chunk 2 was 2nd in, 1st out.
    expect(screen.getByTestId('rerank-move-2')).toHaveTextContent('→ 1')
  })

  it('shows no movement marker for a casualty', () => {
    render(<RerankInspector before={before} after={after} reranker="CrossEncoderReranker" />)
    expect(screen.queryByTestId('rerank-move-3')).not.toBeInTheDocument()
  })

  it('shows both fusion and rerank scores on the survivors', () => {
    render(<RerankInspector before={before} after={after} reranker="CrossEncoderReranker" />)
    expect(screen.getByTestId('rerank-out-2')).toHaveTextContent('f=0.01610')
    expect(screen.getByTestId('rerank-out-2')).toHaveTextContent('r=0.990')
  })

  it('names the live reranker', () => {
    render(<RerankInspector before={before} after={after} reranker="CrossEncoderReranker" />)
    expect(screen.getByTestId('rerank-name')).toHaveTextContent('CrossEncoderReranker')
  })

  it('raises a visible warning when the null reranker is active', () => {
    // §2.4: not an acceptable state at GATE 1, so it must be impossible to miss.
    render(<RerankInspector before={before} after={after} reranker="NullReranker" />)
    expect(screen.getByRole('alert')).toHaveTextContent('cross-encoder is not loaded')
  })

  it('shows no warning for the real reranker', () => {
    render(<RerankInspector before={before} after={after} reranker="CrossEncoderReranker" />)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})
