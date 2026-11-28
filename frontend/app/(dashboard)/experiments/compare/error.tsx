'use client'

import { Alert, Button } from '@/components/ui'
import { DashboardPageShell } from '@/components/layout'

interface Props {
  error: Error & { digest?: string }
  reset: () => void
}

export default function Error({ error, reset }: Props) {
  return (
    <DashboardPageShell>
      <Alert
        variant="danger"
        aria-live="assertive"
        title="Experiment comparison failed to load"
        description={error?.message || 'An unexpected error occurred.'}
        action={
          <Button type="button" variant="outline" size="sm" onClick={reset}>
            Try again
          </Button>
        }
      />
    </DashboardPageShell>
  )
}
