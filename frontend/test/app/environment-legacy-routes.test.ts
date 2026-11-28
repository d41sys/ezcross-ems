import { describe, expect, it, vi } from 'vitest'

vi.mock('next/navigation', () => ({
  redirect: vi.fn((href: string): never => {
    throw new Error(`redirect:${href}`)
  }),
}))

describe('legacy dashboard environment routes', () => {
  it('redirects the legacy environment detail path to the canonical route', async () => {
    const { default: LegacyEnvironmentPage } = await import(
      '@/app/(dashboard)/dashboard/environments/[id]/page'
    )

    await expect(LegacyEnvironmentPage({ params: Promise.resolve({ id: '12' }) })).rejects.toThrow(
      'redirect:/environments/12',
    )
  })
})
