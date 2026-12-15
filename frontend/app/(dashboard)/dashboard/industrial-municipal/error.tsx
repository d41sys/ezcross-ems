'use client'

import { RouteError } from '@/components/layout'

interface Props {
  error: Error & { digest?: string }
  reset: () => void
}

export default function IndustrialMunicipalError({ error, reset }: Props) {
  return <RouteError error={error} reset={reset} label="Industrial & Municipal Flex" />
}
