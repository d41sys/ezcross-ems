'use client'

import type { ReactNode } from 'react'
import { DesignSystemProvider } from './design-system-provider'
import { TooltipProvider } from '@/components/ui'
import '@/lib/echarts-theme'

export function Providers({ children }: { children: ReactNode }) {
  return (
    <DesignSystemProvider>
      <TooltipProvider>
        {children}
      </TooltipProvider>
    </DesignSystemProvider>
  )
}
