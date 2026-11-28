import { Button, Spinner, Stack, Text } from '@/components/ui'

interface PlaygroundLoadingProps {
  /** Replaces the spinner with the message and a retry. */
  error?: string | null
  onRetry?: () => void
}

const TITLE = 'Preparing your forecast playground'

/** Full-page wait while a draft forecast is created: matrix spinner and one line of what is happening. */
export function PlaygroundLoading({ error = null, onRetry }: PlaygroundLoadingProps) {
  return (
    <div
      role={error ? 'alert' : 'status'}
      aria-busy={error ? undefined : true}
      className="flex min-h-[60dvh] flex-col items-center justify-center gap-5 px-6 text-center"
    >
      {!error && <Spinner variant="matrix" size="xl" ariaLabel={TITLE} />}
      <Stack gap={1.5} align="center" className="max-w-sm">
        <Text as="h1" size="lg" weight="semibold">
          {error ? 'The playground could not be created' : `${TITLE}…`}
        </Text>
        <Text size="sm" tone="muted">
          {error ?? 'Setting up a draft you can profile, run and compare.'}
        </Text>
      </Stack>
      {error && onRetry && (
        <Button variant="outline" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  )
}
