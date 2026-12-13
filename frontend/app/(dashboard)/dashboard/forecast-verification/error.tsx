'use client'

import { Alert, AlertDescription, AlertTitle, Button } from '@/components/ui'

interface Props {
  error: Error & { digest?: string }
  reset: () => void
}

export default function ForecastVerificationError({ error, reset }: Props) {
  return (
    <div className="flex min-h-[60vh] items-center justify-center">
      <div className="max-w-sm text-center">
        <Alert variant="danger" aria-live="assertive" className="p-6">
          <AlertTitle className="mb-2 text-lg font-semibold text-(--text-default)">
            Forecast verification failed to load
          </AlertTitle>
          <AlertDescription className="mb-4">
            {error?.message || 'An unexpected error occurred.'}
          </AlertDescription>
          <Button type="button" variant="outline" onClick={reset}>
            Try again
          </Button>
        </Alert>
      </div>
    </div>
  )
}
