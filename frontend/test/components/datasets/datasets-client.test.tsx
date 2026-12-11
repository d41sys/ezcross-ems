import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'token' } } }),
}))

import { DatasetsClient } from '@/components/datasets/datasets-client'

const props = {
  datasets: [],
  loading: false,
  onRefresh: () => {},
  onRequestDelete: () => {},
  uploadOpen: false,
  onUploadOpenChange: () => {},
}

describe('DatasetsClient', () => {
  it('shows the load error without claiming the library is empty', () => {
    render(<DatasetsClient {...props} error="Failed to load datasets." />)
    expect(screen.getByText('Failed to load datasets.')).toBeTruthy()
    expect(screen.queryByText('No datasets yet')).toBeNull()
  })

  it('shows the empty state when the list loaded and is empty', () => {
    render(<DatasetsClient {...props} error={null} />)
    expect(screen.getByText('No datasets yet')).toBeTruthy()
  })
})
