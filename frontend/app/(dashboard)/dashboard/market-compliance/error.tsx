'use client'

import { RouteError } from '@/components/layout/route-error'

interface Props {
  error: Error & { digest?: string }
  reset: () => void
}

export default function MarketComplianceRouteError({ error, reset }: Props) {
  return (
    <RouteError
      error={error}
      reset={reset}
      label="Market compliance workbench"
    />
  )
}
