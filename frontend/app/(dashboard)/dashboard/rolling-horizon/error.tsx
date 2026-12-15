'use client'

import { RollingHorizonError } from '@/components/dispatch-studies/rolling-horizon-loading'

interface Props {
  error: Error & { digest?: string }
  reset: () => void
}

export default function Error({ error, reset }: Props) {
  return <RollingHorizonError error={error} reset={reset} />
}
