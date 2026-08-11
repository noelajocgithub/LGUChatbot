import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Answer } from './Answer'
import { answerFixture, catalogSource } from '../mocks/fixtures'

/** §9.4: both source classes appear, distinctly rendered (GATE 3 item 3). */
describe('Answer', () => {
  const mixed = {
    ...answerFixture,
    sources: [...answerFixture.sources, catalogSource],
  }

  it('renders the prose answer with citation chips', () => {
    render(<Answer answer={answerFixture} />)
    expect(screen.getByTestId('answer')).toHaveTextContent('five hundred pesos')
    expect(screen.getByTestId('citation-S1')).toBeInTheDocument()
  })

  it('renders a service card for a catalog source', () => {
    render(<Answer answer={mixed} />)
    expect(screen.getByTestId('service-card-C1')).toBeInTheDocument()
  })

  it('shows both source classes distinctly', () => {
    // Documents are cited inline; services render as cards. The two must not
    // be presented as the same kind of thing (§9.4).
    render(<Answer answer={mixed} />)
    expect(screen.getByTestId('service-cards')).toBeInTheDocument()
    expect(screen.getByTestId('citation-S1')).toBeInTheDocument()
  })

  it('does not cite a catalog row inline', () => {
    // A service row has its own card; an inline [C1] chip would imply the
    // reader should go looking for it among the ordinance sources.
    render(<Answer answer={mixed} />)
    expect(screen.queryByTestId('citation-C1')).not.toBeInTheDocument()
  })

  it('is an elevated card, not a bare block of prose', () => {
    render(<Answer answer={answerFixture} />)
    expect(screen.getByTestId('answer').className).toContain('shadow-card')
  })

  it('renders a bold run without changing its size', () => {
    // Hierarchy inside an answer comes from weight, never from font-size
    // (DECISIONS 2026-08-07-01).
    const bolded = {
      ...answerFixture,
      claims: [{ text: '**Tax Incentives** are granted for five years.', sources: ['S1'] }],
    }
    render(<Answer answer={bolded} />)
    const strong = screen.getByText('Tax Incentives')
    expect(strong.tagName).toBe('STRONG')
    expect(strong.className).not.toMatch(/text-(lg|xl|2xl)/)
  })

  it('renders no card section when there are no catalog sources', () => {
    render(<Answer answer={answerFixture} />)
    expect(screen.queryByTestId('service-cards')).not.toBeInTheDocument()
  })

  it('warns when the answer cites a lapsed source', () => {
    render(<Answer answer={{ ...answerFixture, has_lapsed_sources: true }} />)
    expect(screen.getByTestId('lapsed-notice')).toHaveTextContent(/superseded|expired/)
  })

  it('shows the no-answer text when every claim was dropped', () => {
    render(<Answer answer={{ ...answerFixture, claims: [], answer: 'I could not find' }} />)
    expect(screen.getByTestId('no-answer')).toHaveTextContent('I could not find')
  })
})
