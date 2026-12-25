'use client'

import { ChevronLeft, ChevronRight, Users } from '@/components/ui/solar-icons'
import { Button, Text, Separator, Stack, SlidingHighlight } from '@/components/ui'
import { cn } from '@/lib/utils'

export interface LECItem {
  id: number
  name: string
  building_ids: number[]
  transformer_capacity_kw: number
  color: string
}

interface LECFilterPanelProps {
  lecs: LECItem[]
  activeLecId: number | null
  hoveredLecId: number | null
  isCollapsed: boolean
  onToggleCollapse: () => void
  onHoverLec: (id: number | null) => void
  onSelectLec: (id: number | null) => void
}

export function LECFilterPanel({
  lecs,
  activeLecId,
  hoveredLecId,
  isCollapsed,
  onToggleCollapse,
  onHoverLec,
  onSelectLec,
}: LECFilterPanelProps) {
  if (lecs.length === 0) return null

  return (
    <div
      className="pointer-events-auto fixed right-4 z-30"
      style={{ top: '140px' }}
    >
      {/* Collapsed pill — always rendered, visibility toggled */}
      <div
        className={cn(
          'absolute right-0 top-0 origin-top-right',
          'transition-[transform,opacity] duration-250 ease-[cubic-bezier(0.32,0.72,0,1)]',
          isCollapsed
            ? 'pointer-events-auto scale-100 opacity-100'
            : 'pointer-events-none scale-95 opacity-0',
        )}
      >
        <Button
          variant="ghost"
          size="sm"
          onClick={onToggleCollapse}
          className="gap-2 rounded-full border border-(--border-subtle) bg-(--surface-bg) px-3"
          aria-label="Expand communities"
        >
          <ChevronLeft className="h-3.5 w-3.5 text-(--text-soft)" />
          <Users className="h-3.5 w-3.5 text-(--text-soft)" />
          <Text size="sm" weight="semibold" className="text-numeric">
            {lecs.length}
          </Text>
        </Button>
      </div>

      {/* Expanded panel — always rendered, visibility toggled */}
      <div
        className={cn(
          'w-full max-w-[13.75rem] origin-top-right overflow-hidden rounded-token-lg',
          'border border-(--border-subtle) bg-(--surface-bg)',
          'transition-[transform,opacity] duration-250 ease-[cubic-bezier(0.32,0.72,0,1)]',
          isCollapsed
            ? 'pointer-events-none scale-95 opacity-0'
            : 'pointer-events-auto scale-100 opacity-100',
        )}
      >
        <div className="flex flex-col gap-0">
          {/* Header */}
          <Stack direction="row" gap={3} align="center" justify="between" className="px-3 py-2">
            <div className="flex items-center gap-2">
              <Users className="h-3.5 w-3.5 text-(--text-soft)" />
              <Text size="sm" weight="semibold">
                Communities
              </Text>
            </div>
            <Button
              variant="ghost"
              size="icon"
              onClick={onToggleCollapse}
              className="h-5 w-5 rounded text-(--text-soft)"
              aria-label="Collapse communities"
            >
              <ChevronRight className="h-3 w-3" />
            </Button>
          </Stack>

          <Separator className="mx-2" />

          {/* List */}
          <div className="relative isolate flex flex-col gap-0 max-h-[280px] overflow-y-auto p-1">
            {/* Rests on the selected row; follows the pointer and the community hovered on the map (`data-highlighted`). */}
            <SlidingHighlight
              active="[data-lec-row][data-highlighted]"
              items="[data-lec-row]"
              className="rounded-token-md bg-(--surface-subtle)"
            />
            <Button
              data-lec-row=""
              data-highlighted={hoveredLecId === null && activeLecId === null ? '' : undefined}
              aria-pressed={activeLecId === null}
              variant="ghost"
              size="sm"
              onClick={() => onSelectLec(null)}
              onMouseEnter={() => onHoverLec(null)}
              onMouseLeave={() => onHoverLec(null)}
              className={cn(
                'h-auto w-full justify-between rounded-token-md px-2.5 py-1.5 hover:bg-transparent active:scale-100',
                activeLecId === null
                  ? 'text-(--text-default)'
                  : 'font-normal text-(--text-soft) hover:text-(--text-default)',
              )}
            >
              <Text size="sm" weight="medium">All buildings</Text>
              <Text size="sm" tone="soft" className="text-numeric">
                {lecs.reduce((sum, l) => sum + l.building_ids.length, 0)}
              </Text>
            </Button>

            {lecs.map((lec) => {
              const isActive = activeLecId === lec.id
              const isHovered = hoveredLecId === lec.id

              return (
                <Button
                  key={lec.id}
                  variant="ghost"
                  data-lec-row=""
                  data-highlighted={(hoveredLecId ?? activeLecId) === lec.id ? '' : undefined}
                  aria-pressed={isActive}
                  size="sm"
                  onClick={() => onSelectLec(isActive ? null : lec.id)}
                  onMouseEnter={() => onHoverLec(lec.id)}
                  onMouseLeave={() => onHoverLec(null)}
                  className="group h-auto w-full items-start justify-start gap-2 rounded-token-md px-2.5 py-1.5 font-normal hover:bg-transparent active:scale-100"
                >
                  {/* Color dot */}
                  <div
                    className="mt-1 h-2 w-2 shrink-0 rounded-full transition-opacity duration-150"
                    style={{
                      backgroundColor: lec.color,
                      opacity: isActive ? 1 : isHovered ? 0.8 : 0.45,
                    }}
                  />
                  <div className="flex flex-col gap-0 min-w-0 flex-1 text-left">
                    <Text
                      size="sm"
                      className={cn(
                        'truncate font-medium transition-colors duration-150',
                        isActive ? 'text-(--text-default)' : 'text-(--text-soft) group-hover:text-(--text-default)',
                      )}
                    >
                      {lec.name}
                    </Text>
                    <Text size="sm" tone="soft" className="text-numeric">
                      {lec.building_ids.length} bldgs · {lec.transformer_capacity_kw} kW
                    </Text>
                  </div>
                  <div
                    aria-hidden="true"
                    className={cn(
                      'mt-1 h-1.5 w-1.5 shrink-0 rounded-full transition-opacity duration-150 motion-reduce:transition-none',
                      isActive ? 'opacity-100' : 'opacity-0',
                    )}
                    style={{ backgroundColor: lec.color }}
                  />
                </Button>
              )
            })}
          </div>
        </div>
      </div>
    </div>
  )
}
