'use client'

import { RouteError } from '@/components/layout'

interface ErrorProps {
  error: Error & { digest?: string }
  reset: () => void
}

export default function HeavyIndustryOffshoreError({ error, reset }: ErrorProps) {
  return <RouteError error={error} reset={reset} label="Heavy Industry & Offshore Studio" />
}
