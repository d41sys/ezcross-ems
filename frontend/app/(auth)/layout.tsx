import type { ReactNode } from 'react'

import { Stack } from '@/components/ui'

export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <Stack align="center" justify="center" className="min-h-screen bg-(--surface-canvas) p-6 md:p-10">
      {children}
    </Stack>
  )
}
