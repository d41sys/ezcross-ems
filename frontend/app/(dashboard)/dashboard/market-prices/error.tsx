'use client'

import { RouteError } from '@/components/layout/route-error'

interface Props {
  error: Error & { digest?: string }
  reset: () => void
}

export default function MarketPricesError({ error, reset }: Props) {
  return <RouteError error={error} reset={reset} label="Day-ahead market prices" />
}
