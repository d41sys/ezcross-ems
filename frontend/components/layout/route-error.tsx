'use client'
// digires-ds-escape: error boundary stays dependency-free during partial hydration.

import { useEffect } from 'react'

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
 * Self-contained error boundary UI — deliberately uses no UI library
 * components (Button, lucide-react, etc.) so CVA/tailwind-merge never run
 * inside an error boundary where the module graph may be partially hydrated.
 */
export function RouteError({ error, reset, label }: RouteErrorProps) {
  useEffect(() => {
    console.error(`[${label ?? 'route'}] boundary caught:`, error)
  }, [error, label])

  return (
    <div
      role="alert"
      aria-live="assertive"
      style={{ display: 'flex', minHeight: 320, alignItems: 'center', justifyContent: 'center', padding: 24 }}
    >
      <div style={{
        width: '100%', maxWidth: 384, border: '1px solid var(--border-default)',
        background: 'var(--surface-bg)', borderRadius: 12, padding: 24, textAlign: 'center',
      }}>
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="var(--danger-solid)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ margin: '0 auto 12px', display: 'block' }}>
          <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" />
          <path d="M12 9v4" /><path d="M12 17h.01" />
        </svg>
        <h2 style={{ margin: '0 0 4px', fontSize: 13, fontWeight: 600, color: 'var(--text-default)' }}>
          {label ? `${label} failed to load` : 'This section failed to load'}
        </h2>
        <p style={{ margin: '0 0 20px', fontSize: 13, color: 'var(--text-soft)', overflow: 'hidden', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical' }}>
          {getErrorMessage(error)}
        </p>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, justifyContent: 'center' }}>
          {/* digires-ds-escape: error boundary stays dependency-free during partial hydration. */}
          <button
            type="button"
            onClick={reset}
            aria-label="Retry"
            style={{
              display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
              height: 32, padding: '0 16px', borderRadius: 8, cursor: 'pointer',
              border: '1px solid var(--interactive-primary-bg)', background: 'var(--interactive-primary-bg)',
              color: 'var(--interactive-primary-text)', fontSize: 13, fontWeight: 500,
            }}
          >
            Retry
          </button>
          <a
            href="/dashboard"
            style={{
              display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
              height: 32, padding: '0 16px', borderRadius: 8,
              border: '1px solid var(--border-default)', background: 'var(--surface-bg)',
              color: 'var(--text-default)', fontSize: 13, fontWeight: 500, textDecoration: 'none',
            }}
          >
            Back to dashboard
          </a>
        </div>
      </div>
    </div>
  )
}
