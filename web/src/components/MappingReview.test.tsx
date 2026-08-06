import { useState } from 'react'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { MappingReview, findBlockingConflicts } from './MappingReview'
import type { FieldMapping, MappingProposal } from '../lib/adminApi'

function field(overrides: Partial<FieldMapping> = {}): FieldMapping {
  return {
    source_column: 'Service Name',
    field_key: 'service_name',
    label: 'Service Name',
    data_type: 'text',
    semantic_role: 'name',
    searchable: true,
    display_order: 0,
    rationale: "column name matched 'name'",
    needs_llm: false,
    samples: ['New Business Permit', 'Barangay Clearance'],
    ...overrides,
  }
}

const FEE_NAME = field({
  source_column: 'fee_name',
  field_key: 'fee_name',
  label: 'Fee Name',
  data_type: 'text',
  semantic_role: 'fee',
  display_order: 1,
  rationale: "column name matched 'fee'",
  samples: ['Mayor’s Permit Fee'],
})

const AMOUNT = field({
  source_column: 'amount_php',
  field_key: 'amount_php',
  label: 'Amount Php',
  data_type: 'money',
  semantic_role: 'fee',
  display_order: 2,
  rationale: 'values look like money',
  samples: ['₱1,200.00', '₱500.00'],
})

function proposal(fields: FieldMapping[]): MappingProposal {
  return {
    name: "Citizen's Charter",
    source_file: 'services.csv',
    fields,
    preview: [
      {
        service_name: 'New Business Permit',
        fee_name: 'Permit Fee',
        amount_php: '1200',
      },
    ],
    total_rows: 15,
    notes: ['still unmapped, and safe to leave as none: Remarks'],
  }
}

/** Wires state the way `CatalogPanel` does, so edits actually round-trip. */
function Harness({
  fields: initial,
  onCommit = vi.fn(),
}: {
  fields: FieldMapping[]
  onCommit?: () => void
}) {
  const [fields, setFields] = useState(initial)
  const [replace, setReplace] = useState(true)
  return (
    <MappingReview
      proposal={proposal(initial)}
      fields={fields}
      onChange={setFields}
      onCommit={onCommit}
      onCancel={vi.fn()}
      replaceExisting={replace}
      onReplaceExistingChange={setReplace}
    />
  )
}

describe('findBlockingConflicts', () => {
  it('names both columns when two claim one single-valued role', () => {
    const conflicts = findBlockingConflicts([FEE_NAME, AMOUNT])
    expect(conflicts).toHaveLength(1)
    expect(conflicts[0]).toContain('fee_name')
    expect(conflicts[0]).toContain('amount_php')
    expect(conflicts[0]).toContain('fee')
  })

  it('allows several columns to share a multi-valued role', () => {
    // `requirements` and `category` are not single-valued: a service may list
    // several of each, and splitting them across columns is normal.
    const a = field({
      source_column: 'req_1',
      field_key: 'req_1',
      semantic_role: 'requirements',
    })
    const b = field({
      source_column: 'req_2',
      field_key: 'req_2',
      semantic_role: 'requirements',
    })
    expect(findBlockingConflicts([a, b])).toEqual([])
  })

  it('does not treat unmapped columns as colliding', () => {
    const a = field({
      source_column: 'a',
      field_key: 'a',
      semantic_role: null,
    })
    const b = field({
      source_column: 'b',
      field_key: 'b',
      semantic_role: null,
    })
    expect(findBlockingConflicts([a, b])).toEqual([])
  })
})

describe('MappingReview', () => {
  it('shows sample values beside every proposed role', () => {
    // The whole point of the screen: the column name is what fooled the rules,
    // so the admin has to be looking at the data.
    render(<Harness fields={[field(), AMOUNT]} />)
    const row = screen.getByTestId('mapping-row-amount_php')
    expect(within(row).getByText('₱1,200.00')).toBeInTheDocument()
  })

  it('explains why each role was chosen', () => {
    render(<Harness fields={[field()]} />)
    expect(screen.getByTestId('mapping-row-service_name')).toHaveTextContent(
      "column name matched 'name'",
    )
  })

  it('flags the columns the rules could not decide', () => {
    const unsure = field({
      source_column: 'Remarks',
      field_key: 'remarks',
      semantic_role: null,
      needs_llm: true,
      rationale: 'no pattern matched',
    })
    render(<Harness fields={[field(), unsure]} />)
    expect(screen.getByTestId('mapping-row-remarks')).toHaveAttribute('data-unresolved', 'true')
    expect(screen.getByTestId('mapping-row-remarks')).toHaveTextContent(
      'the rules could not decide',
    )
  })

  it('blocks the import while two columns claim one single-valued role', () => {
    // This is the `fee_name` / `amount_php` collision. A warning would have
    // been clicked through; the button is disabled instead.
    render(<Harness fields={[field(), FEE_NAME, AMOUNT]} />)
    expect(screen.getByTestId('mapping-conflicts')).toHaveTextContent('both claim "fee"')
    expect(screen.getByRole('button', { name: /Import 15 row/ })).toBeDisabled()
  })

  it('unblocks once the admin resolves the collision', async () => {
    const user = userEvent.setup()
    render(<Harness fields={[field(), FEE_NAME, AMOUNT]} />)

    await user.selectOptions(screen.getByLabelText('Role for fee_name'), '')

    expect(screen.queryByTestId('mapping-conflicts')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Import 15 row/ })).toBeEnabled()
  })

  it('lets the admin reassign a role the rules got wrong', async () => {
    const user = userEvent.setup()
    // `requires_fee` is a boolean flag the name-based rule wanted to call a fee.
    const flag = field({
      source_column: 'requires_fee',
      field_key: 'requires_fee',
      data_type: 'boolean',
      semantic_role: null,
    })
    render(<Harness fields={[field(), flag]} />)

    const select = screen.getByLabelText('Role for requires_fee')
    await user.selectOptions(select, 'category')
    expect(select).toHaveValue('category')
  })

  it('warns but does not block when nothing is mapped to name', () => {
    render(<Harness fields={[AMOUNT]} />)
    expect(screen.getByTestId('no-name-warning')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Import 15 row/ })).toBeEnabled()
  })

  it('says plainly that nothing has been imported yet', () => {
    render(<Harness fields={[field()]} />)
    expect(screen.getByTestId('mapping-review')).toHaveTextContent('Nothing has been imported yet')
  })

  it('commits the edited mapping, not the proposed one', async () => {
    const user = userEvent.setup()
    const onCommit = vi.fn()
    render(<Harness fields={[field(), AMOUNT]} onCommit={onCommit} />)

    await user.selectOptions(screen.getByLabelText('Role for amount_php'), 'processing_time')
    await user.click(screen.getByRole('button', { name: /Import 15 row/ }))

    expect(onCommit).toHaveBeenCalledOnce()
    expect(screen.getByLabelText('Role for amount_php')).toHaveValue('processing_time')
  })

  it('shows the notes the server returned', () => {
    render(<Harness fields={[field()]} />)
    expect(screen.getByTestId('proposal-notes')).toHaveTextContent('safe to leave as none')
  })

  it('previews rows under the field labels', () => {
    render(<Harness fields={[field(), AMOUNT]} />)
    expect(screen.getByTestId('mapping-preview')).toHaveTextContent('New Business Permit')
  })

  it('offers to replace an earlier import of the same name', () => {
    render(<Harness fields={[field()]} />)
    expect(screen.getByRole('checkbox', { name: /Replace any earlier import/ })).toBeChecked()
    expect(screen.getByTestId('mapping-review')).toHaveTextContent('deactivated, not')
  })
})
