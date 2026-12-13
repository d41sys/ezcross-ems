'use client'

import { RouteError } from '@/components/layout'

export default function Error({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  return <RouteError error={error} reset={reset} label="compare optimization runs" />
}
