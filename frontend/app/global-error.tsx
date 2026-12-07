'use client'

import Link from 'next/link'

import { Button, WarningWorkbenchIcon } from '@/components/ui'

interface GlobalErrorProps {
  error: Error & { digest?: string }
  reset: () => void
}

export default function GlobalError({ error, reset }: GlobalErrorProps) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-(--surface-canvas) p-4 text-(--text-default)">
        <div role="alert" aria-live="assertive" className="flex min-h-[calc(100vh-2rem)] items-center justify-center">
          <div className="w-full max-w-md rounded-(--radius-xl) border border-(--border-default) bg-(--surface-bg) p-8 text-center">
            <WarningWorkbenchIcon className="mx-auto mb-4 size-6 text-(--danger-solid)" aria-hidden="true" />
            <h1 className="mb-2 text-xl font-semibold">Something went wrong</h1>
            <p className="mb-6 text-sm text-(--text-soft)">
              {error.message !== '' ? error.message : 'An unexpected error occurred. Please try again.'}
            </p>
            <div className="flex flex-col justify-center gap-3 sm:flex-row">
              <Button
                type="button"
                onClick={reset}
                className="h-auto rounded-(--radius-lg) px-6 py-2"
              >
                Try again
              </Button>
              <Button
                asChild
                variant="outline"
                className="h-auto rounded-(--radius-lg) border-(--border-subtle) px-6 py-2 text-(--text-soft) hover:bg-(--surface-subtle)"
              >
                <Link href="/">Go home</Link>
              </Button>
            </div>
          </div>
        </div>
      </body>
    </html>
  )
}
