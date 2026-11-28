'use client'

import { Alert, Button } from '@/components/ui'

interface Props {
  error: Error & { digest?: string }
  reset: () => void
}

export default function Error({ error, reset }: Props) {
  return (
    <div className="flex min-h-[60vh] items-center justify-center p-6">
      <div className="w-full max-w-md">
        <Alert
          variant="danger"
          aria-live="assertive"
          title="Marketing failed to load"
          description={error?.message || 'An unexpected error occurred.'}
          action={
            <Button type="button" variant="outline" size="sm" onClick={reset}>
              Try again
            </Button>
          }
        />
      </div>
    </div>
  )
}
