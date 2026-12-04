'use client'

/**
 * Toolbar — the data-list toolbar (shadcn tasks table / Linear / Vercel):
 *   left  = ToolbarSearch + ToolbarFilters (≤2 Selects or one ToolbarFacetFilter)
 *   right = ToolbarActions (view ToggleGroup + primary action)
 * Active filters render below as removable badges only when present
 * (ToolbarActiveFilters).
 */

import * as React from 'react'
import { ListFilter, Search } from '@/components/ui/solar-icons'
import { cn } from '@/lib/utils'
import { Badge } from './badge'
import { Button } from './button'
import { Text } from './text'
import { Checkbox } from './checkbox'
import { Input } from './input'
import { Popover, PopoverContent, PopoverTrigger } from './popover'
import { MENU_ITEM, MENU_LABEL, MENU_SEPARATOR } from './internal/overlay-classes'
import { SlidingHighlight } from './internal/sliding-highlight'

/** Data-list toolbar row. A labelled group (not an ARIA toolbar: it mixes inputs and buttons). */
function Toolbar({ className, children, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      role="group"
      data-slot="toolbar"
      className={cn('flex w-full flex-wrap items-center gap-2', className)}
      {...props}
    >
      {children}
    </div>
  )
}

interface ToolbarSearchProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'onChange' | 'value'> {
  value: string
  onValueChange: (value: string) => void
}

function ToolbarSearch({ value, onValueChange, className, placeholder = 'Search', ...props }: ToolbarSearchProps) {
  return (
    <div className={cn('relative min-w-[12rem] flex-1 sm:max-w-xs', className)}>
      <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-(--text-muted)" aria-hidden="true" />
      <Input
        type="search"
        value={value}
        onChange={(e) => onValueChange(e.target.value)}
        placeholder={placeholder}
        aria-label={props['aria-label'] ?? placeholder}
        className="h-7 pl-9"
        {...props}
      />
    </div>
  )
}

function ToolbarFilters({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return <div data-slot="toolbar-filters" className={cn('flex flex-wrap items-center gap-2', className)} {...props} />
}

function ToolbarActions({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return <div data-slot="toolbar-actions" className={cn('ml-auto flex items-center gap-2', className)} {...props} />
}

export interface ToolbarFacetOption {
  value: string
  label: string
  count?: number
}

interface ToolbarFacetFilterProps {
  title: string
  options: ToolbarFacetOption[]
  selected: string[]
  onSelectedChange: (next: string[]) => void
  /** Leading icon for the trigger (default: ListFilter). */
  icon?: React.ReactNode
}

/** Single facet filter: a select-style trigger opening a popover of checkbox rows, with an active count. */
function ToolbarFacetFilter({ title, options, selected, onSelectedChange, icon }: ToolbarFacetFilterProps) {
  const toggle = (value: string) =>
    onSelectedChange(selected.includes(value) ? selected.filter((v) => v !== value) : [...selected, value])

  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="outline" size="sm" className="gap-1.5">
          {icon ?? <ListFilter aria-hidden="true" />}
          {title}
          {selected.length > 0 && (
            <Text as="span" mono size="xs" tone="default" className="rounded-sm bg-(--surface-subtle) px-1.5">
              {selected.length}
            </Text>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-56 p-1">
        <div className={MENU_LABEL}>{title}</div>
        <div className="relative isolate flex flex-col gap-px" role="group" aria-label={title}>
          <SlidingHighlight items="[data-slot=facet-option]" className="rounded-xs bg-(--surface-subtle)" />
          {options.map((opt) => {
            const on = selected.includes(opt.value)
            return (
              <Text
                as="label"
                key={opt.value}
                data-slot="facet-option"
                className={cn(MENU_ITEM, 'cursor-pointer gap-2.5 leading-normal')}
              >
                <Checkbox indicator="none" checked={on} onCheckedChange={() => toggle(opt.value)} />
                <Text as="span" truncate className="min-w-0 flex-1">{opt.label}</Text>
                {opt.count !== undefined && <Text as="span" mono size="xs" tone="muted">{opt.count}</Text>}
              </Text>
            )
          })}
        </div>
        {selected.length > 0 && (
          <>
            <div className={MENU_SEPARATOR} />
            <Button variant="ghost" size="sm" className="w-full rounded-md font-normal" onClick={() => onSelectedChange([])}>
              Clear filters
            </Button>
          </>
        )}
      </PopoverContent>
    </Popover>
  )
}

export interface ToolbarActiveFilter {
  key: string
  label: React.ReactNode
  onRemove: () => void
}

/** Removable filter chips; renders nothing when no filter is active. */
function ToolbarActiveFilters({ filters, onClearAll, className }: { filters: ToolbarActiveFilter[]; onClearAll?: () => void; className?: string }) {
  if (filters.length === 0) return null
  return (
    <div data-slot="toolbar-active-filters" className={cn('flex flex-wrap items-center gap-1.5', className)}>
      {filters.map((f) => (
        <Badge
          key={f.key}
          variant="neutral"
          size="sm"
          onRemove={f.onRemove}
          removeLabel={`Remove filter ${typeof f.label === 'string' ? f.label : f.key}`}
        >
          {f.label}
        </Badge>
      ))}
      {onClearAll && (
        <Button variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={onClearAll}>
          Clear all
        </Button>
      )}
    </div>
  )
}

export { Toolbar, ToolbarSearch, ToolbarFilters, ToolbarActions, ToolbarFacetFilter, ToolbarActiveFilters }
