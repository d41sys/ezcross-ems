import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent, within } from '@testing-library/react'
import { DatasetTable } from '@/components/datasets/dataset-table'
import type { Dataset } from '@/lib/api/datasets'

const DATASETS: Dataset[] = [
  {
    id: 1, name: 'weather_2024.csv', description: 'Hourly weather',
    file_type: 'CSV', category: 'WEATHER', file_size_bytes: 98000, row_count: 8760,
    metadata_: null, tags: [], uploaded_by: 1,
    created_at: '2026-05-03T10:00:00Z', updated_at: '2026-05-03T10:00:00Z',
  },
  {
    id: 2, name: 'energy.csv', description: null,
    file_type: 'CSV', category: 'DEMAND', file_size_bytes: 50000, row_count: 4380,
    metadata_: null, tags: [], uploaded_by: 1,
    created_at: '2026-05-04T10:00:00Z', updated_at: '2026-05-04T10:00:00Z',
  },
]

describe('DatasetTable', () => {
  const action = <button type="button">Upload Dataset</button>

  it('renders all dataset names', () => {
    render(<DatasetTable datasets={DATASETS} onEdit={() => {}} onDelete={() => {}} onDownload={() => {}} />)
    expect(screen.getByText('weather_2024.csv')).toBeTruthy()
    expect(screen.getByText('energy.csv')).toBeTruthy()
  })

  it('calls onEdit with correct id when preview is clicked', () => {
    const onEdit = vi.fn()
    render(<DatasetTable datasets={DATASETS} onEdit={onEdit} onDelete={() => {}} onDownload={() => {}} />)
    // Phase 3b: use specific label (sort order is now newest-first)
    fireEvent.click(screen.getByLabelText(`Preview ${DATASETS[0].name}`))
    expect(onEdit).toHaveBeenCalledWith(DATASETS[0].id)
  })

  it('calls onDownload with correct id when download is clicked', () => {
    const onDownload = vi.fn()
    render(<DatasetTable datasets={DATASETS} onEdit={() => {}} onDelete={() => {}} onDownload={onDownload} />)
    fireEvent.click(screen.getByLabelText(`Download ${DATASETS[0].name}`))
    expect(onDownload).toHaveBeenCalledWith(DATASETS[0].id)
  })

  it('calls onDelete with correct id when delete is clicked', () => {
    const onDelete = vi.fn()
    render(<DatasetTable datasets={DATASETS} onEdit={() => {}} onDelete={onDelete} onDownload={() => {}} />)
    fireEvent.click(screen.getByLabelText(`Delete ${DATASETS[0].name}`))
    expect(onDelete).toHaveBeenCalledWith(DATASETS[0].id)
  })

  it('shows the primary action in the toolbar, and in the empty state', () => {
    const { rerender } = render(
      <DatasetTable datasets={DATASETS} onEdit={() => {}} onDelete={() => {}} action={action} />,
    )
    const toolbar = screen.getByRole('group', { name: 'Dataset filters' })
    expect(within(toolbar).getByRole('button', { name: 'Upload Dataset' })).toBeTruthy()

    rerender(<DatasetTable datasets={[]} onEdit={() => {}} onDelete={() => {}} action={action} />)
    expect(screen.getByRole('button', { name: 'Upload Dataset' })).toBeTruthy()
  })
})
