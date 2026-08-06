import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { IndexingBanner } from './IndexingBanner'

/** §2.6: a real product state, not an error. It must never read as a failure. */
describe('IndexingBanner', () => {
  it('states that chat resumes, in the specified words', () => {
    render(<IndexingBanner />)
    expect(screen.getByTestId('indexing-banner')).toHaveTextContent(
      'Indexing in progress — chat resumes when it finishes.',
    )
  })

  it('is announced as a status, not an alert', () => {
    render(<IndexingBanner />)
    expect(screen.getByRole('status')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('shows live progress when known', () => {
    render(<IndexingBanner progress={0.42} filename="Ord._6815-2023.json" />)
    expect(screen.getByTestId('indexing-banner')).toHaveTextContent('42% complete')
    expect(screen.getByTestId('indexing-banner')).toHaveTextContent('Ord._6815-2023.json')
  })

  it('omits progress when it is not known', () => {
    render(<IndexingBanner />)
    expect(screen.getByTestId('indexing-banner').textContent).not.toContain('%')
  })
})
