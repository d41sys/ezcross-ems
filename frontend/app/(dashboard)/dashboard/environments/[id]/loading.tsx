import { Skeleton } from '@/components/ui'

function ToolbarButtonSkeleton() {
  return <Skeleton className="h-8 rounded-lg" width={108} />
}

export default function Loading() {
  return (
    <div
      role="status"
      aria-label="Loading energy system editor"
      aria-busy="true"
      className="look-grid relative flex h-full flex-col overflow-hidden"
    >
      <div className="absolute left-4 top-4 z-10">
        <Skeleton variant="circular" width={32} height={32} />
      </div>

      <div className="absolute left-4 top-28 z-10 w-[184px] rounded-xl bg-(--surface-bg) p-3 shadow-float">
        <Skeleton className="mb-3 h-3 w-20 rounded" />
        <div className="space-y-2">
          {Array.from({ length: 4 }).map((_, index) => (
            <div key={index} className="flex items-center gap-2 px-2 py-1.5">
              <Skeleton width={24} height={24} className="rounded-token-sm" />
              <Skeleton className="h-4 flex-1 rounded" />
            </div>
          ))}
        </div>
      </div>

      <div className="absolute right-4 top-4 z-10 flex items-center gap-2">
        <ToolbarButtonSkeleton />
        <ToolbarButtonSkeleton />
        <ToolbarButtonSkeleton />
        <Skeleton className="h-9 rounded-lg" width={96} />
      </div>

      <div className="relative h-full w-full">
        <div className="absolute left-[15%] top-[54%]">
          <Skeleton className="h-[92px] w-[176px] rounded-xl" />
        </div>
        <div className="absolute right-[9%] top-[24%]">
          <Skeleton className="h-[92px] w-[176px] rounded-xl" />
        </div>
        <div className="absolute right-[9%] top-[53%]">
          <Skeleton className="h-[92px] w-[176px] rounded-xl" />
        </div>

        <Skeleton variant="circular" width={16} height={16} className="absolute left-[34%] top-[42.9%]" />
        <Skeleton variant="circular" width={16} height={16} className="absolute left-[49%] top-[42.9%]" />
        <Skeleton variant="circular" width={16} height={16} className="absolute left-[64%] top-[42.9%]" />
        <Skeleton variant="circular" width={16} height={16} className="absolute left-[57%] top-[23.8%]" />
        <Skeleton variant="circular" width={16} height={16} className="absolute left-[73%] top-[23.8%]" />
      </div>

      <div className="absolute bottom-4 left-1/2 z-10 -translate-x-1/2">
        <div className="flex items-center gap-3 rounded-xl bg-(--surface-bg) px-4 py-2 shadow-float">
          <Skeleton variant="circular" width={16} height={16} />
          <Skeleton variant="circular" width={16} height={16} />
          <Skeleton variant="circular" width={16} height={16} />
        </div>
      </div>

      <div className="absolute right-4 top-20 z-10 w-[320px]">
        <div className="rounded-xl bg-(--surface-bg) p-4 shadow-float">
          <div className="flex items-start gap-3">
            <Skeleton variant="circular" width={12} height={12} className="mt-1" />
            <div className="flex-1 space-y-2">
              <Skeleton className="h-5 w-32 rounded" />
              <Skeleton className="h-3 w-40 rounded" />
            </div>
          </div>
          <div className="mt-4 space-y-3">
            {Array.from({ length: 6 }).map((_, index) => (
              <div key={index} className="space-y-1">
                <Skeleton className="h-3 w-20 rounded" />
                <Skeleton className="h-8 w-full rounded-token-sm" />
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
