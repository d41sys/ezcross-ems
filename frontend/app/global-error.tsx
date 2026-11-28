'use client'

import { TriangleAlert } from 'lucide-react'

// digires-ds-escape: Global error must stay provider-free and cannot depend on UI primitives.
interface GlobalErrorProps {
  error: Error & { digest?: string }
  reset: () => void
}

export default function GlobalError({ error, reset }: GlobalErrorProps) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-(--surface-canvas) p-4 text-(--text-default)">
        <div className="flex min-h-[calc(100vh-2rem)] items-center justify-center">
          <div className="w-full max-w-md rounded-(--radius-xl) border border-(--border-default) bg-(--surface-bg) p-8 text-center">
            <TriangleAlert className="mx-auto mb-4 size-6 text-(--danger-solid)" aria-hidden="true" />
            <h1 className="mb-2 text-xl font-semibold">Something went wrong</h1>
            <p className="mb-6 text-sm text-(--text-soft)">
              {error.message !== '' ? error.message : 'An unexpected error occurred. Please try again.'}
            </p>
            <div className="flex flex-col justify-center gap-3 sm:flex-row">
              <button
                type="button"
                onClick={reset}
                className="rounded-(--radius-lg) bg-(--interactive-primary-bg) px-6 py-2 text-sm font-medium text-(--interactive-primary-text) transition-[background-color,transform] duration-150 hover:bg-(--interactive-primary-hover) active:scale-[0.96] focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
              >
                Try again
              </button>
              <button
                type="button"
                onClick={() => {
                  window.location.href = '/'
                }}
                className="rounded-(--radius-lg) border border-(--border-subtle) px-6 py-2 text-sm font-medium text-(--text-soft) transition-[background-color,transform] duration-150 hover:bg-(--surface-subtle) active:scale-[0.96] focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
              >
                Go home
              </button>
            </div>
          </div>
        </div>
      </body>
    </html>
  )
}
