'use client'

// digires-ds-escape: App-level error boundary must stay provider-free and cannot depend on UI primitives.
interface Props {
  error: Error & { digest?: string }
  reset: () => void
}

export default function AppError({ error, reset }: Props) {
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
        <svg style={{ margin: '0 auto 12px', display: 'block' }} width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="var(--danger-solid)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" />
          <path d="M12 9v4" /><path d="M12 17h.01" />
        </svg>
        <h2 style={{ margin: '0 0 4px', fontSize: 14, fontWeight: 600, color: 'var(--text-default)' }}>
          Application failed to load
        </h2>
        <p style={{ margin: '0 0 20px', fontSize: 12, color: 'var(--text-soft)', overflow: 'hidden', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical' }}>
          {error.message !== '' ? error.message : 'An unexpected error occurred.'}
        </p>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, justifyContent: 'center' }}>
          <button
            type="button"
            onClick={reset}
            className="transition-transform duration-150 active:scale-[0.96] focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
            style={{
              display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
              height: 32, padding: '0 16px', borderRadius: 8, border: 'none', cursor: 'pointer',
              background: 'var(--interactive-primary-bg)', color: 'var(--interactive-primary-text)', fontSize: 12, fontWeight: 500,
            }}
          >
            Retry
          </button>
          <a
            href="/dashboard"
            className="transition-transform duration-150 active:scale-[0.96] focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
            style={{
              display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
              height: 32, padding: '0 16px', borderRadius: 8,
              border: '1px solid var(--border-default)', background: 'var(--surface-bg)',
              color: 'var(--text-soft)', fontSize: 12, fontWeight: 500, textDecoration: 'none',
            }}
          >
            Back to Dashboard
          </a>
        </div>
      </div>
    </div>
  )
}
