import * as React from 'react'
import Link from 'next/link'
import { ArrowLeft } from '@/components/ui/solar-icons'
import { cn } from '@/lib/utils'
import { Button } from './button'
import { Card, CardStat, type CardStatTone } from './card'
import { Skeleton, SkeletonStat } from './skeleton'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from './tooltip'
import { Text } from './text'

export interface PageHeaderStat {
  label: string
  value: React.ReactNode
  unit?: string
  delta?: number | string
  trend?: string
  tone?: CardStatTone
  /** Line under the value ("Ready to use", "3 engines"). */
  sublabel?: React.ReactNode
  /** Lucide icon in a tone-tinted tile at the card's top-right. */
  icon?: React.ReactNode
  /** `data-testid` of the metric card. */
  testId?: string
}

type PageHeaderSize = 'sm' | 'md' | 'lg'

export interface PageHeaderProps extends Omit<React.HTMLAttributes<HTMLElement>, 'title'> {
  /** Page or section title. Replaced by a skeleton line while `loading`. */
  title?: React.ReactNode
  /** Mono uppercase label above the title. */
  eyebrow?: React.ReactNode
  /** Supporting copy under the title. Replaced by a skeleton line while `loading`. */
  description?: React.ReactNode
  /** Domain icon shown before the eyebrow (Lucide, decorative). */
  icon?: React.ReactNode
  /** Breadcrumb slot above the title row (use `back` for a single back link). */
  breadcrumbs?: React.ReactNode
  /**
   * Detail/sub pages (new, result, run): ONE inline row "(←) title [badge]". The back link is a
   * round outline icon button whose tooltip and accessible name read "Back to {label}"
   * (the topbar breadcrumb already shows the parent); `description` sits under the title,
   * aligned with it. `eyebrow`, `icon` and `breadcrumbs` are not shown.
   */
  back?: { href: string; label: string }
  /** Status badge next to the title. */
  badge?: React.ReactNode
  /** Right-aligned actions (buttons, filters, exports). */
  actions?: React.ReactNode
  /**
   * KPI row under the header. An array renders one metric card (Card + CardStat) per entry;
   * a node renders as given under a hairline.
   */
  stats?: PageHeaderStat[] | React.ReactNode
  /** Title scale: sm = heading, md = title (default), lg = display. */
  size?: PageHeaderSize
  /** Heading level. Use `h2` when the header introduces a section below the page title. */
  titleAs?: 'h1' | 'h2'
  /** Skeleton lines for title and description, skeleton metric cards for array `stats`; other slots render as given. */
  loading?: boolean
  /** Meta row under the description (status badges, filters, info alert). */
  children?: React.ReactNode
}

const titleVariant = { sm: 'heading', md: 'title', lg: 'display' } as const satisfies Record<PageHeaderSize, string>
const titleSkeleton: Record<PageHeaderSize, string> = { sm: 'h-6 w-48', md: 'h-7 w-64', lg: 'h-9 w-80' }

export function PageHeader({
  title,
  eyebrow,
  description,
  icon,
  breadcrumbs,
  back,
  badge,
  actions,
  stats,
  size = 'md',
  titleAs = 'h1',
  loading = false,
  className,
  children,
  ...props
}: PageHeaderProps) {
  const titleNode = loading ? (
    <Skeleton variant="text" className={back ? 'h-6 w-48' : titleSkeleton[size]} />
  ) : (
    <Text
      as={titleAs}
      variant={back ? 'heading' : titleVariant[size]}
      weight="semibold"
      className="min-w-0 leading-snug [overflow-wrap:anywhere]"
    >
      {title}
    </Text>
  )

  return (
    <header
      data-slot="page-header"
      data-back={back ? '' : undefined}
      aria-busy={loading || undefined}
      className={cn('flex flex-col gap-3', className)}
      {...props}
    >
      {breadcrumbs && !back && (
        <nav aria-label="Breadcrumb" className="flex items-center gap-1.5 text-sm text-(--text-soft)">
          {breadcrumbs}
        </nav>
      )}

      {/* The title keeps at least 20rem: wide actions drop below it instead of squeezing it. */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex min-w-0 flex-[1_1_20rem] flex-col gap-1">
          {back ? (
            <div className="flex min-w-0 items-start gap-3">
              {/* Own provider: the header renders in tests/stories without the app-level one. */}
              <TooltipProvider delayDuration={300}>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button asChild variant="outline" size="icon-sm" className="my-1 shrink-0 text-(--text-soft) hover:text-(--text-default)">
                      <Link href={back.href} aria-label={`Back to ${back.label}`}>
                        <ArrowLeft className="size-4" aria-hidden="true" />
                      </Link>
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent side="bottom">Back to {back.label}</TooltipContent>
                </Tooltip>
              </TooltipProvider>
              <div className="flex min-h-9 min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1">
                {titleNode}
                {badge && <div className="flex shrink-0 items-center">{badge}</div>}
              </div>
            </div>
          ) : (
            <>
              {/* The icon only leads an eyebrow; alone it floats above the title. */}
              {eyebrow && (
                <div data-slot="page-header-eyebrow" className="flex items-center gap-2">
                  {icon && (
                    <span aria-hidden="true" className="flex size-4 shrink-0 items-center justify-center text-(--accent-text) [&_svg]:size-4">
                      {icon}
                    </span>
                  )}
                  {eyebrow && <Text variant="eyebrow">{eyebrow}</Text>}
                </div>
              )}

              <div className="flex flex-wrap items-center gap-2.5">
                {titleNode}
                {badge && <div className="shrink-0">{badge}</div>}
              </div>
            </>
          )}

          {loading ? (
            <Skeleton variant="text" className={cn('mt-1 h-4 w-full max-w-md', back && 'ml-11')} />
          ) : (
            description && (
              <Text tone="soft" className={cn('leading-relaxed', back && 'pl-11')}>
                {description}
              </Text>
            )
          )}

          {children && <div className="mt-2 flex flex-wrap items-center gap-2">{children}</div>}
        </div>

        {actions && <div className="flex max-w-full flex-wrap items-center gap-2">{actions}</div>}
      </div>

      {stats &&
        (Array.isArray(stats) ? (
          // One card split by hairlines, not a row of separate cards. Each cell draws its own right and
          // bottom line into the 1 px gap, so any number of figures works and an empty track stays blank.
          <Card data-slot="page-header-stats" rounded="xl" className="overflow-hidden border-(--border-default) bg-(--surface-bg) shadow-none">
            <div className="grid min-w-0 grid-cols-2 gap-px lg:grid-cols-[repeat(auto-fit,minmax(11rem,1fr))] [&>*]:shadow-[1px_0_0_var(--border-subtle),0_1px_0_var(--border-subtle)]">
              {stats.map((stat) =>
                loading ? (
                  <SkeletonStat key={stat.label} className="min-h-22 justify-between rounded-none border-0" />
                ) : (
                  <div key={stat.label} data-testid={stat.testId} className="px-4 py-3.5">
                    <CardStat
                      label={stat.label}
                      value={stat.value}
                      unit={stat.unit}
                      sublabel={stat.sublabel}
                      delta={stat.delta}
                      trend={stat.trend}
                      tone={stat.tone}
                      icon={stat.icon}
                    />
                  </div>
                ),
              )}
            </div>
          </Card>
        ) : (
          <div className="border-t border-(--border-subtle) pt-3">{stats}</div>
        ))}
    </header>
  )
}
