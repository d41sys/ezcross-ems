import { Skeleton, Spinner, Text } from '@/components/ui'

export default function Loading() {
  return (
    <div
      role="status"
      aria-live="polite"
      aria-label="Loading application"
      className="flex min-h-screen flex-col items-center justify-center gap-4 bg-(--surface-canvas) p-6"
    >
      <div className="flex w-full max-w-sm flex-col items-center gap-4 rounded-xl border border-(--border-default) bg-(--surface-bg) p-6">
        <Spinner size="md" ariaLabel="Loading workspace" />
        <Text size="sm" tone="soft">
          Loading workspace…
        </Text>
        <div className="flex w-full flex-col gap-2">
          <Skeleton className="h-3 w-full rounded" />
          <Skeleton className="h-3 w-2/3 rounded" />
        </div>
      </div>
    </div>
  )
}
