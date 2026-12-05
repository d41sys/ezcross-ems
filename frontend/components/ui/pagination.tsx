'use client'

import * as React from "react"
import { motion, useReducedMotion } from "framer-motion"

import { cn } from "@/lib/utils"
import { type ButtonProps, Button } from "@/components/ui/button"
import { Link } from "@/components/ui/link"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Text } from "@/components/ui/text"
import { ChevronLeftIcon, ChevronRightIcon, MoreDotsIcon } from "@/components/ui/workbench-icons"
import { SlidingHighlight } from "./internal/sliding-highlight"

/**
 * Page buttons are ghosts with no hover fill of their own: a framer-motion `layoutId`
 * active pill glides smoothly when changing pages, while a shared `SlidingHighlight`
 * hover wash glides between non-current buttons.
 */
const PAGE_BUTTON =
  "relative text-numeric hover:bg-transparent aria-[current=page]:font-semibold aria-[current=page]:text-(--text-default)"

function PageHighlights({ includeActive = true }: { includeActive?: boolean }) {
  return (
    <>
      {includeActive && (
        <SlidingHighlight active="[aria-current=page]" className="rounded-[6px] border border-(--border-default) bg-(--surface-bg)" />
      )}
      <SlidingHighlight
        items="[data-slot=button]:not(:disabled):not([aria-current=page]), a:not([aria-disabled=true]):not([aria-current=page])"
        className="rounded-[6px] bg-(--interactive-ghost-hover)"
      />
    </>
  )
}

const Pagination = ({ className, ...props }: React.ComponentProps<"nav">) => (
  <nav
    role="navigation"
    aria-label="pagination"
    className={cn("mx-auto flex w-full justify-center", className)}
    {...props}
  />
)
Pagination.displayName = "Pagination"

const PaginationContent = React.forwardRef<
  HTMLUListElement,
  React.ComponentProps<"ul">
>(({ className, children, ...props }, ref) => (
  // The highlight boxes live in a wrapper: a <ul> may only contain <li> children.
  <div className="relative isolate">
    <PageHighlights />
    <ul ref={ref} className={cn("flex flex-row items-center gap-1", className)} {...props}>
      {children}
    </ul>
  </div>
))
PaginationContent.displayName = "PaginationContent"

const PaginationItem = React.forwardRef<
  HTMLLIElement,
  React.ComponentProps<"li">
>(({ className, ...props }, ref) => (
  <li ref={ref} className={cn("", className)} {...props} />
))
PaginationItem.displayName = "PaginationItem"

type PaginationLinkProps = {
  isActive?: boolean
  isDisabled?: boolean
  href?: React.ComponentProps<typeof Link>["href"]
} & Pick<ButtonProps, "size"> &
  Omit<React.ComponentProps<typeof Link>, "size" | "href">

const PaginationLink = ({
  className,
  isActive,
  isDisabled = false,
  size = "icon",
  href = "#",
  tabIndex,
  ...props
}: PaginationLinkProps) => (
  <Button
    asChild
    variant="ghost"
    size={size}
    className={cn(
      PAGE_BUTTON,
      isDisabled && "pointer-events-none opacity-50",
      className
    )}
  >
    <Link
      {...props}
      href={isDisabled ? (undefined as unknown as string) : href}
      aria-current={isActive ? "page" : props["aria-current"]}
      aria-disabled={isDisabled ? true : props["aria-disabled"]}
      tabIndex={isDisabled ? -1 : tabIndex}
    />
  </Button>
)
PaginationLink.displayName = "PaginationLink"

const PaginationPrevious = ({
  className,
  ...props
}: React.ComponentProps<typeof PaginationLink>) => (
  <PaginationLink
    aria-label="Go to previous page"
    size="default"
    className={cn("gap-1 pl-2.5", className)}
    {...props}
  >
    <ChevronLeftIcon className="size-3.5" aria-hidden="true" />
    <Text as="span">Previous</Text>
  </PaginationLink>
)
PaginationPrevious.displayName = "PaginationPrevious"

const PaginationNext = ({
  className,
  ...props
}: React.ComponentProps<typeof PaginationLink>) => (
  <PaginationLink
    aria-label="Go to next page"
    size="default"
    className={cn("gap-1 pr-2.5", className)}
    {...props}
  >
    <Text as="span">Next</Text>
    <ChevronRightIcon className="size-3.5" aria-hidden="true" />
  </PaginationLink>
)
PaginationNext.displayName = "PaginationNext"

const PaginationEllipsis = ({
  className,
  ...props
}: React.ComponentProps<"span">) => (
  <span
    aria-hidden
    className={cn("flex size-7 items-center justify-center", className)}
    {...props}
  >
    <MoreDotsIcon className="size-3.5" aria-hidden="true" />
    <Text as="span" className="sr-only">More pages</Text>
  </span>
)
PaginationEllipsis.displayName = "PaginationEllipsis"
/** Page list with ellipsis: 1 … 4 5 6 … 12 (always first, last, current ±1). */
function pageWindow(page: number, pageCount: number): (number | "ellipsis")[] {
  if (pageCount <= 7) return Array.from({ length: pageCount }, (_, i) => i + 1)
  const pages: (number | "ellipsis")[] = [1]
  const start = Math.max(2, page - 1)
  const end = Math.min(pageCount - 1, page + 1)
  if (start > 2) pages.push("ellipsis")
  for (let p = start; p <= end; p++) pages.push(p)
  if (end < pageCount - 1) pages.push("ellipsis")
  pages.push(pageCount)
  return pages
}

export interface DataPaginationProps {
  /** Current page, 1-indexed. */
  page: number
  pageCount: number
  onPageChange: (page: number) => void
  /** Total number of records (drives the summary). */
  total: number
  pageSize: number
  /** Show a page-size Select when provided. */
  onPageSizeChange?: (size: number) => void
  pageSizeOptions?: number[]
  /** Noun used in the summary, e.g. "datasets". */
  itemLabel?: string
  /** Compact: summary + prev/next with "page / count", no page numbers. */
  compact?: boolean
  className?: string
}

/**
 * List footer pagination for record tables (datasets, experiments, …).
 * Controlled; built on the Pagination primitives above.
 */
function DataPagination({
  page,
  pageCount,
  onPageChange,
  total,
  pageSize,
  onPageSizeChange,
  pageSizeOptions = [8, 16, 32],
  itemLabel,
  compact = false,
  className,
}: DataPaginationProps) {
  const layoutId = `pagination-active-${React.useId()}`
  const reduceMotion = useReducedMotion()
  const safeCount = Math.max(1, pageCount)
  const start = total === 0 ? 0 : (page - 1) * pageSize + 1
  const end = Math.min(page * pageSize, total)

  return (
    <div className={cn("flex flex-wrap items-center justify-between gap-3 text-xs text-(--text-soft)", className)}>
      <Text as="p" size="xs" tone="soft" className="leading-normal">
        Showing <Text as="span" mono size="xs" tone="default">{start}–{end}</Text> of{" "}
        <Text as="span" mono size="xs" tone="default">{total}</Text>
        {itemLabel ? ` ${itemLabel}` : null}
      </Text>
      <div className="flex items-center gap-3">
        {onPageSizeChange && (
          <Select value={String(pageSize)} onValueChange={(v) => onPageSizeChange(Number(v))}>
            <SelectTrigger aria-label="Rows per page" className="h-7 w-[4.5rem] text-numeric">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {pageSizeOptions.map((size) => (
                <SelectItem key={size} value={String(size)} className="text-numeric">{size}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
        <nav role="navigation" aria-label="Pagination" className="relative isolate flex items-center gap-0.5">
          <PageHighlights includeActive={false} />
          <Button
            variant="ghost"
            size="sm"
            className="h-7 gap-1 rounded-[6px] px-2 hover:bg-transparent"
            aria-label="Previous"
            disabled={page <= 1}
            onClick={() => onPageChange(page - 1)}
          >
            <ChevronLeftIcon className="size-3.5" aria-hidden="true" />
            {!compact && <Text as="span" size="xs" className="hidden sm:inline">Previous</Text>}
          </Button>
          {compact ? (
            <Text as="span" mono tone="muted" size="xs" className="whitespace-nowrap px-1">
              {page} / {safeCount}
            </Text>
          ) : (
            pageWindow(page, safeCount).map((p, i) =>
              p === "ellipsis" ? (
                <PaginationEllipsis key={`e${i}`} className="size-7" />
              ) : (
                <Button
                  key={p}
                  variant="ghost"
                  size="sm"
                  aria-label={`Page ${p}`}
                  aria-current={p === page ? "page" : undefined}
                  className={cn(PAGE_BUTTON, "h-7 min-w-7 rounded-[6px] px-2")}
                  onClick={() => onPageChange(p)}
                >
                  {p === page && (
                    <motion.span
                      layoutId={layoutId}
                      aria-hidden="true"
                      className="pointer-events-none absolute inset-0 -z-10 rounded-[6px] border border-(--border-default) bg-(--surface-bg)"
                      transition={reduceMotion ? { duration: 0 } : { duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
                    />
                  )}
                  <span className="relative">{p}</span>
                </Button>
              )
            )
          )}
          <Button
            variant="ghost"
            size="sm"
            className="h-7 gap-1 rounded-[6px] px-2 hover:bg-transparent"
            aria-label="Next"
            disabled={page >= safeCount}
            onClick={() => onPageChange(page + 1)}
          >
            {!compact && <Text as="span" size="xs" className="hidden sm:inline">Next</Text>}
            <ChevronRightIcon className="size-3.5" aria-hidden="true" />
          </Button>
        </nav>
      </div>
    </div>
  )
}

export {
  DataPagination,
  Pagination,
  PaginationContent,
  PaginationEllipsis,
  PaginationItem,
  PaginationLink,
  PaginationNext,
  PaginationPrevious,
}
