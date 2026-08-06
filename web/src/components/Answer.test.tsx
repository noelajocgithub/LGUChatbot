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
    expect(screen.getByTestId('chip-0-S1')).toBeInTheDocument()
  })

  it('renders a service card for a catalog source', () => {
    render(<Answer answer={mixed} />)
    expect(screen.getByTestId('service-card-C1')).toBeInTheDocument()
  })

  it('shows both source classes distinctly', () => {
    render(<Answer answer={mixed} />)
    expect(screen.getByTestId('service-cards')).toBeInTheDocument()
    expect(screen.getByTestId('rail-stamp-S1')).toBeInTheDocument()
  })

  it('keeps catalog rows off the provenance rail', () => {
    // They have their own cards; duplicating them on the rail would imply the
    // rail is the place to look for them.
    render(<Answer answer={mixed} />)
    expect(screen.queryByTestId('rail-stamp-C1')).not.toBeInTheDocument()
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
