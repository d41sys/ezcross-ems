'use client'

import { DistrictPlanningErrorView } from '@/components/district-planning/district-planning-loading'

interface Props {
  error: Error & { digest?: string }
  reset: () => void
}

export default function DistrictPlanningError({ error, reset }: Props) {
  return <DistrictPlanningErrorView message={error?.message} onRetry={reset} />
}
