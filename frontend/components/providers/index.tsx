'use client'

import type { ReactNode } from 'react'
import { SolarProvider } from '@solar-icons/react/lib/SolarProvider'
import { DesignSystemProvider } from './design-system-provider'
import { TooltipProvider } from '@/components/ui'
import '@/lib/echarts-theme'

export function Providers({ children }: { children: ReactNode }) {
  return (
    <SolarProvider strokeWidth={1.6} secondaryOpacity={0.38}>
      <DesignSystemProvider>
        <TooltipProvider>
          {children}
        </TooltipProvider>
      </DesignSystemProvider>
    </SolarProvider>
  )
}
