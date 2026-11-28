'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'
import { Button } from './button'
import { Text } from './text'
import { CHART_GROW_TRANSITION, useElementSize, useGrowIn } from './internal/use-chart-motion'

/** Colour tokens a group or tile can use (energy node palette + brand). */
export type TreemapTone = 'brand' | 'pv' | 'bess' | 'heat-pump' | 'boiler' | 'grid' | 'demand'

export interface TreemapItem {
  id: string
  name: string
  value: number
  category?: string
  unit?: string
  description?: string
  metadata?: Record<string, string | number>
  tone?: TreemapTone
}

export interface TreemapGroup {
  name: string
  items: TreemapItem[]
  tone?: TreemapTone
}

export interface SquarifiedTile<T = TreemapItem> {
  item: T
  x: number
  y: number
  width: number
  height: number
  percentage: number
}

/**
 * Pure squarified treemap layout algorithm (Bruls, Huizing, van Wijk).
 * Exported pure function for computing coordinate rectangles.
 */
export function squarify<T extends { value: number }>(
  items: T[],
  width: number,
  height: number,
  xOffset = 0,
  yOffset = 0,
): SquarifiedTile<T>[] {
  if (items.length === 0 || width <= 0 || height <= 0) return []

  const sorted = [...items].sort((a, b) => b.value - a.value)
  const totalValue = sorted.reduce((sum, d) => sum + (d.value > 0 ? d.value : 0), 0)
  if (totalValue <= 0) return []

  const totalArea = width * height
  const elements = sorted.map((item) => ({
    item,
    area: (Math.max(0, item.value) / totalValue) * totalArea,
    percentage: (Math.max(0, item.value) / totalValue) * 100,
  }))

  const results: SquarifiedTile<T>[] = []

  function worst(row: typeof elements, length: number): number {
    if (row.length === 0 || length <= 0) return Infinity
    const rowArea = row.reduce((s, el) => s + el.area, 0)
    const rowLength = rowArea / length
    if (rowLength <= 0) return Infinity

    let maxAspect = 0
    for (const el of row) {
      const itemLength = el.area / rowLength
      if (itemLength <= 0) continue
      const aspect = Math.max(rowLength / itemLength, itemLength / rowLength)
      if (aspect > maxAspect) maxAspect = aspect
    }
    return maxAspect
  }

  function layoutRow(
    row: typeof elements,
    w: number,
    h: number,
    x: number,
    y: number,
    vertical: boolean,
  ) {
    const rowArea = row.reduce((s, el) => s + el.area, 0)
    const rowLength = vertical ? rowArea / w : rowArea / h

    let offset = 0
    for (const el of row) {
      const itemLength = el.area / rowLength
      if (vertical) {
        results.push({
          item: el.item,
          x: x + offset,
          y,
          width: itemLength,
          height: rowLength,
          percentage: el.percentage,
        })
        offset += itemLength
      } else {
        results.push({
          item: el.item,
          x,
          y: y + offset,
          width: rowLength,
          height: itemLength,
          percentage: el.percentage,
        })
        offset += itemLength
      }
    }
  }

  let curX = xOffset
  let curY = yOffset
  let curW = width
  let curH = height
  let currentRow: typeof elements = []

  for (let i = 0; i < elements.length; i++) {
    const el = elements[i]
    const vertical = curW < curH
    const side = vertical ? curW : curH

    const currentWorst = worst(currentRow, side)
    const candidateRow = [...currentRow, el]
    const candidateWorst = worst(candidateRow, side)

    if (currentRow.length === 0 || candidateWorst <= currentWorst) {
      currentRow = candidateRow
    } else {
      layoutRow(currentRow, curW, curH, curX, curY, vertical)
      const rowArea = currentRow.reduce((s, e) => s + e.area, 0)
      const rowLength = vertical ? rowArea / curW : rowArea / curH

      if (vertical) {
        curY += rowLength
        curH -= rowLength
      } else {
        curX += rowLength
        curW -= rowLength
      }

      currentRow = [el]
    }
  }

  if (currentRow.length > 0) {
    const vertical = curW < curH
    layoutRow(currentRow, curW, curH, curX, curY, vertical)
  }

  return results
}

const TONE_VAR: Record<TreemapTone, string> = {
  brand: 'var(--interactive-primary-bg)',
  pv: 'var(--node-pv)',
  bess: 'var(--node-bess)',
  'heat-pump': 'var(--node-heat-pump)',
  boiler: 'var(--node-boiler)',
  grid: 'var(--node-grid)',
  demand: 'var(--node-elec-demand)',
}

/** Default tone per group index when a group has none. */
const GROUP_TONES: TreemapTone[] = ['brand', 'bess', 'pv', 'heat-pump', 'grid', 'boiler']

const GROUP_HEADER_PX = 22

export interface TreemapProps extends React.HTMLAttributes<HTMLElement> {
  /** Flat items; grouped by `category` when set */
  items?: TreemapItem[]
  /** Grouped items (takes precedence over `items`) */
  groups?: TreemapGroup[]
  caption?: string
  description?: string
  valueFormatter?: (value: number) => string
  /** Unit appended to values when an item has none */
  unit?: string
  /** Group legend with share per group (default: shown when groups are named) */
  showLegend?: boolean
  className?: string
  /** Height of the treemap area (default 'h-80') */
  heightClassName?: string
}

interface LaidOutTile {
  item: TreemapItem
  group: string
  /** Order of the group and of the tile inside it, for the reveal stagger. */
  groupIndex: number
  indexInGroup: number
  tone: TreemapTone
  x: number
  y: number
  width: number
  height: number
  share: number
}

interface LaidOutHeader {
  name: string
  tone: TreemapTone
  x: number
  y: number
  width: number
  share: number
}

interface GroupRect {
  name: string
  tone: TreemapTone
  x: number
  y: number
  width: number
  height: number
}

const positive = (value: number) => (value > 0 ? value : 0)

export const Treemap = React.forwardRef<HTMLElement, TreemapProps>(
  (
    {
      items,
      groups: explicitGroups,
      caption,
      description,
      valueFormatter = (value) => value.toLocaleString('en-US'),
      unit = '',
      showLegend,
      className,
      heightClassName = 'h-80',
      ...props
    },
    ref,
  ) => {
    const grown = useGrowIn()
    // The staggered wipe runs once; afterwards hover changes transition immediately.
    const [revealed, setRevealed] = React.useState(false)
    React.useEffect(() => {
      if (!grown) return
      const id = window.setTimeout(() => setRevealed(true), 1400)
      return () => window.clearTimeout(id)
    }, [grown])
    const [areaRef, { width, height }] = useElementSize<HTMLDivElement>()
    // Hovering a tile or a legend entry spotlights its group; the hovered tile gets the strongest fill.
    const [activeGroup, setActiveGroup] = React.useState<string | null>(null)
    const [activeTile, setActiveTile] = React.useState<string | null>(null)

    const groups: TreemapGroup[] = React.useMemo(() => {
      if (explicitGroups?.length) return explicitGroups
      if (!items?.length) return []
      const byCategory = new Map<string, TreemapItem[]>()
      for (const item of items) {
        const key = item.category ?? ''
        byCategory.set(key, [...(byCategory.get(key) ?? []), item])
      }
      return Array.from(byCategory, ([name, groupItems]) => ({ name, items: groupItems }))
    }, [explicitGroups, items])

    const grandTotal = groups.reduce(
      (sum, group) => sum + group.items.reduce((s, item) => s + positive(item.value), 0),
      0,
    )
    const namedGroups = groups.some((group) => group.name)

    const { tiles, headers, groupRects } = React.useMemo(() => {
      const tiles: LaidOutTile[] = []
      const headers: LaidOutHeader[] = []
      const groupRects: GroupRect[] = []
      if (width <= 0 || height <= 0 || grandTotal <= 0) return { tiles, headers, groupRects }

      const groupNodes = groups.map((group, index) => ({
        group,
        tone: group.tone ?? GROUP_TONES[index % GROUP_TONES.length],
        value: group.items.reduce((s, item) => s + positive(item.value), 0),
      }))

      let groupIndex = 0
      for (const rect of squarify(groupNodes, width, height)) {
        const { group, tone, value } = rect.item
        groupRects.push({ name: group.name, tone, x: rect.x, y: rect.y, width: rect.width, height: rect.height })
        const share = (value / grandTotal) * 100
        const hasHeader = namedGroups && Boolean(group.name) && rect.height > GROUP_HEADER_PX * 2.5 && rect.width > 80
        if (hasHeader) {
          headers.push({ name: group.name, tone, x: rect.x, y: rect.y, width: rect.width, share })
        }
        const offset = hasHeader ? GROUP_HEADER_PX : 0
        let indexInGroup = 0
        for (const tile of squarify(group.items, rect.width, rect.height - offset, rect.x, rect.y + offset)) {
          tiles.push({
            item: tile.item,
            group: group.name,
            groupIndex,
            indexInGroup: indexInGroup++,
            tone: tile.item.tone ?? tone,
            x: tile.x,
            y: tile.y,
            width: tile.width,
            height: tile.height,
            share: (positive(tile.item.value) / grandTotal) * 100,
          })
        }
        groupIndex++
      }
      return { tiles, headers, groupRects }
    }, [groups, grandTotal, namedGroups, width, height])

    // Rank of each tile by value (1 = largest), shown in the detail card.
    const rank = React.useMemo(() => {
      const order = [...tiles].sort((a, b) => b.item.value - a.item.value)
      return new Map(order.map((tile, index) => [tile.item.id, index + 1]))
    }, [tiles])

    const legend = showLegend ?? namedGroups

    // Detail card follows the pointer (keyboard focus pins it above the tile's centre).
    const [point, setPoint] = React.useState<{ x: number; y: number } | null>(null)
    const pointFromEvent = (event: React.PointerEvent) => {
      const area = areaRef.current?.getBoundingClientRect()
      if (area) setPoint({ x: event.clientX - area.left, y: event.clientY - area.top })
    }
    const activate = (tile: LaidOutTile) => {
      setActiveGroup(tile.group)
      setActiveTile(tile.item.id)
    }
    const tileById = React.useMemo(() => new Map(tiles.map((tile) => [tile.item.id, tile])), [tiles])
    const current = activeTile ? tileById.get(activeTile) : undefined
    const groupFrame = activeGroup !== null ? groupRects.find((rect) => rect.name === activeGroup) : undefined

    // Arrow keys move focus to the nearest tile in that direction (centre to centre).
    const onKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
      const dir = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key]
      const id = (event.target as HTMLElement).dataset.tileId
      const from = id ? tileById.get(id) : undefined
      if (!dir || !from) return
      const cx = from.x + from.width / 2
      const cy = from.y + from.height / 2
      let best: { tile: LaidOutTile; score: number } | null = null
      for (const tile of tiles) {
        const dx = tile.x + tile.width / 2 - cx
        const dy = tile.y + tile.height / 2 - cy
        const along = dx * dir[0] + dy * dir[1]
        if (tile === from || along <= 0) continue
        const score = along + Math.abs(dx * dir[1] + dy * dir[0]) * 2
        if (!best || score < best.score) best = { tile, score }
      }
      if (!best) return
      event.preventDefault()
      areaRef.current?.querySelector<HTMLElement>(`[data-tile-id="${CSS.escape(best.tile.item.id)}"]`)?.focus()
    }

    const cardFlipX = point !== null && point.x > width - 220
    const cardFlipY = point !== null && point.y > height - 110

    return (
      <figure
        ref={ref}
        data-slot="treemap"
        className={cn('flex w-full min-w-0 flex-col gap-3', className)}
        {...props}
      >
        {(caption || description) && (
          <figcaption className="flex min-w-0 flex-col gap-0.5">
            {caption && <Text as="span" variant="eyebrow">{caption}</Text>}
            {description && <Text as="span" variant="small">{description}</Text>}
          </figcaption>
        )}

        <div className="relative">
          <div
            ref={areaRef}
            className={cn('relative w-full min-w-0 overflow-hidden rounded-md bg-(--border-subtle)', heightClassName)}
            onPointerLeave={() => {
              setActiveGroup(null)
              setActiveTile(null)
              setPoint(null)
            }}
            onKeyDown={onKeyDown}
          >
            {headers.map((header) => (
              <div
                key={header.name}
                aria-hidden="true"
                className={cn(
                  'absolute flex items-center justify-between gap-2 bg-(--surface-bg) px-2 text-eyebrow-sm transition-[opacity,color] duration-200',
                  activeGroup === header.name ? 'text-(--text-default)' : 'text-(--text-muted)',
                  activeGroup && activeGroup !== header.name && 'opacity-50',
                )}
                style={{ left: header.x, top: header.y, width: header.width, height: GROUP_HEADER_PX - 1 }}
              >
                <span className="flex min-w-0 items-center gap-1.5">
                  <span className="size-1.5 shrink-0" style={{ backgroundColor: TONE_VAR[header.tone] }} />
                  <Text as="span" truncate title={header.name} className="truncate text-eyebrow-sm leading-none">{header.name}</Text>
                </span>
                <Text as="span" mono className="shrink-0 text-eyebrow-sm leading-none">{Math.round(header.share)}%</Text>
              </div>
            ))}
  
            {tiles.map((tile) => {
              const tileUnit = tile.item.unit || unit
              const formatted = `${valueFormatter(tile.item.value)}${tileUnit ? ` ${tileUnit}` : ''}`
              const showLabel = tile.width >= 72 && tile.height >= 40
              const showValue = showLabel || (tile.width >= 48 && tile.height >= 22)
              // Large tiles lead with their share as a figure; the value sits beside it.
              const showFigure = tile.width >= 132 && tile.height >= 96
              const tone = TONE_VAR[tile.tone]
              const isTile = activeTile === tile.item.id
              const inGroup = !activeGroup || activeGroup === tile.group
              // Groups reveal one after another; tiles inside a group wipe in quickly.
              const delay = `${tile.groupIndex * 110 + Math.min(tile.indexInGroup, 8) * 35}ms`
              return (
                <Button
                  key={tile.item.id}
                  variant="bare"
                  size="bare"
                  type="button"
                  data-tile-id={tile.item.id}
                  aria-label={`${tile.item.name}: ${formatted} (${Math.round(tile.share)}%)`}
                  onPointerEnter={() => activate(tile)}
                  onPointerMove={pointFromEvent}
                  onFocus={() => {
                    activate(tile)
                    setPoint({ x: tile.x + tile.width / 2, y: tile.y + 8 })
                  }}
                  className={cn(
                    'absolute p-px text-left transition-[left,top,width,height,clip-path]',
                    CHART_GROW_TRANSITION,
                    'focus-visible:z-10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
                    isTile && 'z-10',
                    'active:scale-100 justify-start gap-0 font-normal',
                  )}
                  style={{
                    left: tile.x,
                    top: tile.y,
                    width: tile.width,
                    height: tile.height,
                    clipPath: grown ? 'inset(0 0 0 0)' : 'inset(0 100% 0 0)',
                    transitionDelay: revealed ? '0ms' : delay,
                  }}
                >
                  <span
                    className={cn(
                      'relative flex h-full w-full flex-col justify-between gap-0.5 overflow-hidden rounded-[3px] p-2 transition-[background-color,box-shadow,opacity,filter] duration-300 ease-out',
                      // Out-of-focus groups recede: fainter and desaturated, never hidden.
                      !inGroup && 'opacity-45 saturate-[0.35]',
                    )}
                    style={{
                      boxShadow: isTile ? `inset 0 0 0 1.5px ${tone}` : `inset 0 2px 0 0 ${tone}`,
                      backgroundColor: `color-mix(in srgb, ${tone} ${isTile ? 24 : inGroup && activeGroup ? 16 : 12}%, var(--surface-bg))`,
                    }}
                  >
                    {showLabel && (
                      <Text as="span" size="xs" weight="medium" tone="default" truncate className="truncate">
                        {tile.item.name}
                      </Text>
                    )}
                    {showFigure ? (
                      <span className="flex min-w-0 items-baseline gap-2">
                        <Text as="span" mono size="2xl" tone="default" leading="none">
                          {Math.round(tile.share)}
                          <Text as="span" size="sm" tone="soft">%</Text>
                        </Text>
                        <Text as="span" mono size="xs" tone="soft" truncate className="truncate">{formatted}</Text>
                      </span>
                    ) : (
                      showValue && (
                        <Text
                          as="span"
                          mono
                          size="xs"
                          truncate
                          className={cn('truncate transition-colors duration-200', isTile ? 'text-(--text-default)' : 'text-(--text-soft)')}
                        >
                          {formatted}
                        </Text>
                      )
                    )}
                    {/* Share bar along the bottom edge, grows with the tile. */}
                    {showLabel && (
                      <span
                        aria-hidden="true"
                        className="absolute inset-x-0 bottom-0 h-0.5 origin-left transition-transform duration-500 ease-[cubic-bezier(0.22,1,0.36,1)]"
                        style={{ backgroundColor: tone, opacity: 0.5, transform: `scaleX(${grown ? Math.min(1, tile.share / 25) : 0})`, transitionDelay: revealed ? '0ms' : delay }}
                      />
                    )}
                  </span>
                </Button>
              )
            })}
  
            {/* Group frame: glides from group to group as the pointer moves between them. */}
            <span
              aria-hidden="true"
              className="pointer-events-none absolute z-20 rounded-[4px] border-[1.5px] transition-[left,top,width,height,opacity,border-color] duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none"
              style={
                groupFrame
                  ? { left: groupFrame.x, top: groupFrame.y, width: groupFrame.width, height: groupFrame.height, borderColor: TONE_VAR[groupFrame.tone], opacity: 1 }
                  : { left: 0, top: 0, width: '100%', height: '100%', borderColor: 'transparent', opacity: 0 }
              }
            />
  
          </div>
            {/* Detail card (replaces a static tooltip): follows the pointer, flips near the edges. */}
            {current && point && (
              <div
                aria-hidden="true"
                className="pointer-events-none absolute top-0 left-0 z-30 flex w-52 flex-col gap-1.5 rounded-md border border-(--border-default) bg-popover px-3 py-2.5 text-xs transition-transform duration-100 ease-out motion-reduce:transition-none"
                style={{
                  transform: `translate(${cardFlipX ? `calc(${point.x}px - 100% - 12px)` : `${point.x + 12}px`}, ${cardFlipY ? `calc(${point.y}px - 100% - 12px)` : `${point.y + 12}px`})`,
                }}
              >
                <span className="flex items-center justify-between gap-2">
                  <span className="flex min-w-0 items-center gap-1.5">
                    <span className="size-2 shrink-0 rounded-[2px]" style={{ backgroundColor: TONE_VAR[current.tone] }} />
                    <Text as="span" weight="medium" tone="default" truncate className="truncate">{current.item.name}</Text>
                  </span>
                  <Text as="span" mono tone="muted" className="shrink-0">#{rank.get(current.item.id)}</Text>
                </span>
                <span className="flex items-baseline justify-between gap-2">
                  <Text as="span" mono size="sm" tone="default">
                    {valueFormatter(current.item.value)}
                    {(current.item.unit || unit) && <Text as="span" tone="soft"> {current.item.unit || unit}</Text>}
                  </Text>
                  <Text as="span" mono tone="soft">{current.share.toFixed(1)}%</Text>
                </span>
                <span className="relative h-1 overflow-hidden rounded-full bg-(--surface-subtle)">
                  <span
                    className="absolute inset-y-0 left-0 rounded-full"
                    style={{ width: `${Math.min(100, current.share)}%`, backgroundColor: TONE_VAR[current.tone] }}
                  />
                </span>
                {current.group && <Text as="span" tone="muted" className="text-eyebrow-sm leading-none">{current.group}</Text>}
                {current.item.description && <Text as="span" tone="soft">{current.item.description}</Text>}
              </div>
            )}
        </div>

        {legend && (
          <ul className="flex flex-wrap items-center gap-x-4 gap-y-1.5" aria-label="Groups">
            {groups.map((group, index) => {
              const tone = group.tone ?? GROUP_TONES[index % GROUP_TONES.length]
              const total = group.items.reduce((s, item) => s + positive(item.value), 0)
              const dimmed = activeGroup !== null && activeGroup !== group.name
              return (
                <li
                  key={group.name || index}
                  onPointerEnter={() => setActiveGroup(group.name)}
                  onPointerLeave={() => setActiveGroup(null)}
                  className={cn(
                    'flex min-w-0 cursor-default items-center gap-1.5 text-eyebrow-sm text-(--text-muted) transition-opacity duration-200',
                    dimmed && 'opacity-40',
                  )}
                >
                  <span className="size-2 shrink-0 rounded-[2px]" style={{ backgroundColor: TONE_VAR[tone] }} />
                  <Text as="span" truncate title={group.name} className="truncate text-eyebrow-sm leading-none">{group.name}</Text>
                  <Text as="span" mono tone="soft" className="text-eyebrow-sm leading-none">
                    {grandTotal > 0 ? Math.round((total / grandTotal) * 100) : 0}%
                  </Text>
                </li>
              )
            })}
          </ul>
        )}
      </figure>
    )
  },
)

Treemap.displayName = 'Treemap'
