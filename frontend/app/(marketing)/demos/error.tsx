'use client'

import { Alert, Button } from '@/components/ui'

interface Props {
  error: Error & { digest?: string }
  reset: () => void
}

export default function Error({ error, reset }: Props) {
  return (
    <div className="mx-auto flex min-h-[60vh] w-full max-w-md items-center px-4">
      <Alert
        variant="danger"
        aria-live="assertive"
        className="w-full"
        title="Demos failed to load"
        description={error?.message || 'An unexpected error occurred.'}
        action={
          <Button type="button" variant="ghost" size="sm" onClick={reset}>
            Try again
          </Button>
        }
      />
    </div>
  )
}
