import { StrictMode } from 'react'
import { renderHook, waitFor } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'

import { useEnvironmentData } from '@/app/(dashboard)/environments/[id]/hooks/use-environment-data'

vi.mock('@/lib/api', () => ({
  getEnvironment: vi.fn(async () => ({ id: 12, name: 'Site', metadata_json: {} })),
  getBuildings: vi.fn(async () => []),
  getAssets: vi.fn(async () => []),
  getLecs: vi.fn(async () => []),
  listEnvironmentRuns: vi.fn(async () => []),
}))

describe('useEnvironmentData', () => {
  // A second landing load reset the selection and the undo history about 100 ms after the first click.
  it('hands a replaced load to nobody: onLoaded fires once when the effect runs twice', async () => {
    const onLoaded = vi.fn()
    const { result } = renderHook(
      () => useEnvironmentData({ token: 't', envId: 12, status: 'authenticated', onLoaded, onLoadError: vi.fn(), onUnauthenticated: vi.fn() }),
      { wrapper: StrictMode },
    )
    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(onLoaded).toHaveBeenCalledTimes(1)
  })
})
