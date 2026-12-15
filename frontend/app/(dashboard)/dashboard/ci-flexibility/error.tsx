'use client'

import { RouteError } from '@/components/layout'

export default function CiFlexibilityError({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  return <RouteError error={error} reset={reset} label="C&I Flexibility Studio" />
}
