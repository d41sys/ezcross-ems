import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { CreateProjectEnvModal } from '@/components/dashboard/create-project-env-modal'
import { apiFetch } from '@/lib/api'
import type * as ApiModule from '@/lib/api'

const push = vi.fn()

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: null }),
}))

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof ApiModule>()
  return {
    ...actual,
    apiFetch: vi.fn(),
  }
})

describe('CreateProjectEnvModal', () => {
  it('uses design-system fields and creates a grid environment', async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      id: 9,
      name: 'Eindhoven North',
      description: null,
      environment_type: 'LEC',
      status: 'DRAFT',
      country: 'NL',
      latitude: null,
      longitude: null,
      metadata: null,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    })

    render(<CreateProjectEnvModal token="token" onClose={() => {}} />)

    const inputs = screen.getAllByRole('textbox')
    expect(inputs.length).toBeGreaterThanOrEqual(2)

    fireEvent.change(inputs[0], { target: { value: 'Eindhoven North' } })
    if (inputs[1]) {
      fireEvent.change(inputs[1], { target: { value: 'Grid planning scenario' } })
    }
    fireEvent.click(screen.getByRole('button', { name: /create environment/i }))

    await waitFor(() => {
      expect(apiFetch).toHaveBeenCalledWith('/environments', {
        method: 'POST',
        token: 'token',
        body: expect.stringContaining('Eindhoven North'),
      })
    })
    expect(push).toHaveBeenCalledWith('/environments/9')
  })
})
