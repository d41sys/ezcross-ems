'use client'

import { RouteError } from '@/components/layout'

interface ErrorProps {
  error: Error & { digest?: string }
  reset: () => void
}

export default function AssetDiagnosticsRouteError({ error, reset }: ErrorProps) {
  return <RouteError error={error} reset={reset} label="asset diagnostics" />
}
