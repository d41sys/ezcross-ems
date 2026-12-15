'use client'

import { RouteError } from '@/components/layout'

interface Props {
  error: Error & { digest?: string }
  reset: () => void
}

export default function CommunityMarketsError({ error, reset }: Props) {
  return <RouteError error={error} reset={reset} label="community markets" />
}
