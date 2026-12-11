'use client'

import Link from 'next/link'

import { Button, WarningWorkbenchIcon } from '@/components/ui'

interface Props {
  error: Error & { digest?: string }
  reset: () => void
}

export default function AppError({ error, reset }: Props) {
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
        <h2 className="mb-1 text-sm font-semibold text-(--text-default)">
          Application failed to load
        </h2>
        <p className="mb-5 line-clamp-2 text-xs text-(--text-soft)">
          {error.message !== '' ? error.message : 'An unexpected error occurred.'}
        </p>
        <div className="flex flex-col justify-center gap-2">
          <Button
            type="button"
            size="sm"
            onClick={reset}
            className="h-8 rounded-(--radius-lg) px-4 text-xs"
          >
            Retry
          </Button>
          <Button
            asChild
            variant="outline"
            size="sm"
            className="h-8 rounded-(--radius-lg) px-4 text-xs text-(--text-soft)"
          >
            <Link href="/dashboard">Back to dashboard</Link>
          </Button>
        </div>
      </div>
    </div>
  )
}
