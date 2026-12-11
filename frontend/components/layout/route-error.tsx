'use client'

import Link from 'next/link'
import { useEffect } from 'react'

import { Button, WarningWorkbenchIcon } from '@/components/ui'

interface RouteErrorProps {
  error: (Error & { digest?: string }) | undefined
  reset: () => void
  label?: string
}

function getErrorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message
  if (typeof error === 'string' && error) return error
  return 'An unexpected error occurred.'
}

/**
 * Route-level error boundary fallback using provider-free DS Button primitives
 * and semantic surface tokens.
 */
export function RouteError({ error, reset, label }: RouteErrorProps) {
  useEffect(() => {
    console.error(`[${label ?? 'route'}] boundary caught:`, error)
  }, [error, label])

  return (
    <div
      role="alert"
      aria-live="assertive"
      className="flex min-h-80 items-center justify-center p-6"
    >
      <div className="w-full max-w-96 rounded-(--radius-xl) border border-(--border-default) bg-(--surface-bg) p-6 text-center">
        <WarningWorkbenchIcon
          className="mx-auto mb-3 block size-5 text-(--danger-solid)"
          aria-hidden="true"
        />
        <h2 className="mb-1 text-[13px] font-semibold text-(--text-default)">
          {label ? `${label} failed to load` : 'This section failed to load'}
        </h2>
        <p className="mb-5 line-clamp-2 text-[13px] text-(--text-soft)">
          {getErrorMessage(error)}
        </p>
        <div className="flex flex-col justify-center gap-2">
          <Button
            type="button"
            size="sm"
            onClick={reset}
            aria-label="Retry"
            className="h-8 rounded-(--radius-lg) px-4 text-[13px]"
          >
            Retry
          </Button>
          <Button
            asChild
            variant="outline"
            size="sm"
            className="h-8 rounded-(--radius-lg) px-4 text-[13px]"
          >
            <Link href="/dashboard">Back to dashboard</Link>
          </Button>
        </div>
      </div>
    </div>
  )
}
