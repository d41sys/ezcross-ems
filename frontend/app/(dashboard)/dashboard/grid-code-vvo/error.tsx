'use client'

import { RouteError } from '@/components/layout'

export default function GridCodeVvoError({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  return <RouteError error={error} reset={reset} label="grid code & VVO workbench" />
}
