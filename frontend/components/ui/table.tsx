"use client"

import * as React from "react"

import { cn } from "@/lib/utils"
import { SlidingHighlight } from "./internal/sliding-highlight"

export interface TableProps extends React.HTMLAttributes<HTMLTableElement> {
  /** Draw the bordered, rounded frame (the /forecasting list look). Off when the table sits inside a Card. */
  framed?: boolean
  /**
   * With `scrollable`: the header row stays pinned while rows scroll, so every column keeps its name in view.
   * Turn off only for tables that must grow with the page (e.g. printed documents).
   */
  stickyHeader?: boolean
  /** Height cap of the `stickyHeader` scroll area (a Tailwind class). */
  maxHeightClassName?: string
  /**
   * On by default: the table is its own scroll area (height capped by `maxHeightClassName`) with a
   * pinned header. Off for small tables inside an already-scrolling panel (sheets, drawers): they grow
   * with the panel and only scroll sideways. Either way only the horizontal scrollbar is drawn.
   */
  scrollable?: boolean
}

const TableStickyContext = React.createContext(false)

const Table = React.forwardRef<HTMLTableElement, TableProps>(
  ({ className, framed = true, stickyHeader: stickyHeaderProp = true, scrollable = true, maxHeightClassName = "max-h-[min(70dvh,40rem)]", ...props }, ref) => {
    const stickyHeader = scrollable && stickyHeaderProp
    const scrollerRef = React.useRef<HTMLDivElement>(null)
    const [fade, setFade] = React.useState<{ left: boolean; right: boolean }>({ left: false, right: false })

    const updateFade = React.useCallback(() => {
      const el = scrollerRef.current
      if (!el) return
      const left = el.scrollLeft > 4
      const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 4
      setFade((prev) => (prev.left === left && prev.right === right ? prev : { left, right }))
    }, [])

    React.useEffect(() => {
      const el = scrollerRef.current
      if (!el) return
      updateFade()
      if (typeof ResizeObserver === 'undefined') return
      const observer = new ResizeObserver(updateFade)
      observer.observe(el)
      return () => observer.disconnect()
    }, [updateFade])

    return (
    <div
      data-slot="table-frame"
      className={cn(
        "relative w-full overflow-hidden",
        framed && "rounded-[9px] border border-(--border-subtle) bg-(--surface-bg)",
      )}
    >
      <div
        ref={scrollerRef}
        onScroll={updateFade}
        data-slot="table-container"
        data-sticky-header={stickyHeader || undefined}
        className={cn(
          "relative isolate w-full scrollbar-x-only",
          // Rows scroll without a vertical bar; a table wider than its box shows faded edges.
          scrollable ? "overflow-auto" : "overflow-x-auto overflow-y-hidden",
          stickyHeader && cn("overscroll-contain", maxHeightClassName),
          fade.left && fade.right && "[mask-image:linear-gradient(to_right,transparent,black_20px,black_calc(100%-20px),transparent)]",
          fade.left && !fade.right && "[mask-image:linear-gradient(to_right,transparent,black_20px,black)]",
          !fade.left && fade.right && "[mask-image:linear-gradient(to_right,black,black_calc(100%-20px),transparent)]",
        )}
      >
        {/* Body-row hover: one box glides between rows (header, footer, selected rows and a lone empty-state row excluded). */}
        <SlidingHighlight items="tbody > tr:not([data-state=selected]):not(:only-child)" className="bg-(--surface-hover)" />
        <TableStickyContext.Provider value={stickyHeader}>
          <table
            ref={ref}
            className={cn("w-full caption-bottom text-xs tabular-nums", className)}
            {...props}
          />
        </TableStickyContext.Provider>
      </div>
    </div>
    )
  }
)
Table.displayName = "Table"

const TableHeader = React.forwardRef<
  HTMLTableSectionElement,
  React.HTMLAttributes<HTMLTableSectionElement>
>(({ className, ...props }, ref) => {
  const sticky = React.useContext(TableStickyContext)
  return (
    <thead
      ref={ref}
      className={cn(
        "bg-(--surface-subtle)",
        // Non-sticky headers use a normal row hairline. Sticky headers disable the row border and draw a
        // single opaque inset hairline on each cell so scrolled rows never bleed through and no double line appears.
        sticky
          ? "sticky top-0 z-10 [&_tr]:border-b-0 [&_th]:bg-(--surface-subtle) [&_th]:shadow-[inset_0_-1px_0_var(--border-subtle)]"
          : "[&_tr]:border-b [&_tr]:border-(--border-subtle)",
        className
      )}
      {...props}
    />
  )
})
TableHeader.displayName = "TableHeader"

const TableBody = React.forwardRef<
  HTMLTableSectionElement,
  React.HTMLAttributes<HTMLTableSectionElement>
>(({ className, ...props }, ref) => (
  <tbody
    ref={ref}
    className={cn("[&_tr:last-child]:border-0", className)}
    {...props}
  />
))
TableBody.displayName = "TableBody"

const TableFooter = React.forwardRef<
  HTMLTableSectionElement,
  React.HTMLAttributes<HTMLTableSectionElement>
>(({ className, ...props }, ref) => (
  <tfoot
    ref={ref}
    className={cn(
      "border-t border-(--border-subtle) bg-(--surface-subtle) font-medium [&>tr]:last:border-b-0",
      className
    )}
    {...props}
  />
))
TableFooter.displayName = "TableFooter"

const TableRow = React.forwardRef<
  HTMLTableRowElement,
  React.HTMLAttributes<HTMLTableRowElement>
>(({ className, ...props }, ref) => (
  <tr
    ref={ref}
    data-slot="table-row"
    className={cn(
      "border-b border-(--border-subtle) transition-colors duration-150 data-[state=selected]:bg-(--interactive-selected-bg)",
      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
      className
    )}
    {...props}
  />
))
TableRow.displayName = "TableRow"

export interface TableHeadProps extends React.ThHTMLAttributes<HTMLTableCellElement> {
  /** Right-align the header of a numeric column. */
  numeric?: boolean
}

const TableHead = React.forwardRef<HTMLTableCellElement, TableHeadProps>(
  ({ className, numeric = false, ...props }, ref) => (
    <th
      ref={ref}
      className={cn(
        "h-10 whitespace-nowrap px-4 text-left align-middle text-xs font-medium text-(--text-soft) [&:has([role=checkbox])]:pr-0",
        numeric && "text-right",
        className
      )}
      {...props}
    />
  )
)
TableHead.displayName = "TableHead"

export interface TableCellProps extends React.TdHTMLAttributes<HTMLTableCellElement> {
  /** Right-aligned mono figures for numbers (kWh, €, %, counts, dates). */
  numeric?: boolean
  /**
   * Let prose wrap (descriptions, rationale, notes) at a readable min width. Cells are
   * `nowrap` by default so columns size to content; spanning cells (`colSpan > 1`) always wrap.
   */
  wrap?: boolean
}

const TableCell = React.forwardRef<HTMLTableCellElement, TableCellProps>(
  ({ className, numeric = false, wrap = false, ...props }, ref) => (
    <td
      ref={ref}
      className={cn(
        "px-4 py-3.5 align-middle text-xs text-(--text-default) [&:has([role=checkbox])]:pr-0",
        wrap ? "min-w-64 whitespace-normal" : (props.colSpan ?? 1) > 1 ? "whitespace-normal" : "whitespace-nowrap",
        numeric && "text-right text-numeric",
        className
      )}
      {...props}
    />
  )
)
TableCell.displayName = "TableCell"

const TableCaption = React.forwardRef<
  HTMLTableCaptionElement,
  React.HTMLAttributes<HTMLTableCaptionElement>
>(({ className, ...props }, ref) => (
  <caption
    ref={ref}
    className={cn("mt-4 text-sm text-(--text-muted)", className)}
    {...props}
  />
))
TableCaption.displayName = "TableCaption"

export {
  Table,
  TableHeader,
  TableBody,
  TableFooter,
  TableHead,
  TableRow,
  TableCell,
  TableCaption,
}
