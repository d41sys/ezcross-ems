'use client'

import { useEffect, useState } from 'react'
import { BookTemplate, Pencil, Plus, Trash2, Users } from 'lucide-react'
import { Button, EmptyState, Text, Stack } from '@/components/ui'
import { SlidingHighlight } from '@/components/ui/internal/sliding-highlight'
import type { LECItem } from './lec-filter-panel'
import type { SpatialTemplate } from '@/types/environment-metadata'

type DockTab = 'communities' | 'templates' | null

interface EditorDockProps {
  lecs: LECItem[]
  activeLecId: number | null
  hoveredLecId: number | null
  onHoverLec: (id: number | null) => void
  onSelectLec: (id: number | null) => void
  templates: SpatialTemplate[]
  onApplyTemplate: (template: SpatialTemplate) => void
  onDeleteTemplate: (templateId: string) => void
  onEditTemplate?: (template: SpatialTemplate) => void
  selectedCount: number
  onSaveTemplate: () => void
  onCreateLec?: () => void
  closeSignal?: number
  /** A panel opened: the page closes whatever else sits in the same corner. */
  onOpen?: () => void
}

const TABS: Array<{ id: DockTab & string; icon: typeof Users; label: string }> = [
  { id: 'communities', icon: Users, label: 'Communities' },
  { id: 'templates', icon: BookTemplate, label: 'Templates' },
]

// Soft-borderless design language: flat surface + hairline border, no drop
// shadow; calm hover (soft gray), press scale.
const PANEL_SURFACE = 'var(--surface-bg)'
const PANEL_BORDER = '1px solid var(--border-subtle)'
const EASE_OUT = 'cubic-bezier(0.32,0.72,0,1)'
const EASE_SPRING = 'cubic-bezier(0.34, 1.56, 0.64, 1)'

export function EditorDock({
  lecs,
  activeLecId,
  hoveredLecId,
  onHoverLec,
  onSelectLec,
  templates,
  onApplyTemplate,
  onDeleteTemplate,
  onEditTemplate,
  onCreateLec,
  selectedCount,
  onSaveTemplate,
  closeSignal,
  onOpen,
}: EditorDockProps) {
  const [activeTab, setActiveTab] = useState<DockTab>(null)
  const isExpanded = activeTab !== null

  useEffect(() => {
    if (closeSignal !== undefined) setActiveTab(null) // eslint-disable-line react-hooks/set-state-in-effect
  }, [closeSignal])

  return (
    <>
      {/* Expanded panel — anchored to the top-right corner; grows out of the
          rail. The rail (below) is anchored to the SAME corner at a higher
          z-index so its buttons overlay the panel's top-right edge (ref #14). */}
      <div
        aria-hidden={!isExpanded}
        className="pointer-events-auto absolute right-2 top-2.5 z-30 w-64 origin-top-right rounded-lg shadow-float"
        style={{
          transformOrigin: '100% 0',
          opacity: isExpanded ? 1 : 0,
          transform: isExpanded ? 'scale(1)' : 'scale(0.4)',
          pointerEvents: isExpanded ? 'auto' : 'none',
          transition: `opacity 520ms ${EASE_OUT}, transform 320ms ${EASE_SPRING}`,
        }}
      >
        <div
          className="flex flex-col rounded-lg pr-9"
          style={{ background: PANEL_SURFACE }}
        >
          {activeTab === 'communities' && (
            <div className="flex flex-col gap-0">
              <div className="flex items-center gap-2 px-4 pb-2 pt-3.5 pr-12">
                <Users size={14} className="text-(--text-soft)" />
                <Text as="span" size="sm" className="font-semibold">
                  Communities
                </Text>
              </div>
              <div className="relative isolate flex flex-col gap-0 max-h-[450px] overflow-y-auto p-1.5 pr-2.5 pt-0">
                {/* The box follows the pointer, and the row whose buildings are hovered on the map
                    (`data-highlighted`), so map hover and list hover share one gliding surface. */}
                <SlidingHighlight
                  active="[data-lec-row][data-highlighted]"
                  items="[data-lec-row]"
                  className="rounded-md bg-(--surface-subtle)"
                />
                <Button
                  variant="ghost"
                  data-lec-row=""
                  onClick={() => onSelectLec(null)}
                  onMouseEnter={() => onHoverLec(null)}
                  onMouseLeave={() => onHoverLec(null)}
                  className="flex h-auto w-full items-center justify-between rounded-md px-2.5 py-2 text-left transition-[background-color] duration-150 ease-out hover:bg-transparent"
                  style={{
                    background: activeLecId === null ? 'var(--interactive-selected-bg)' : undefined,
                  }}
                >
                  <Text as="span" size="sm" className="font-medium">All</Text>
                  <Text as="span" size="sm" className="text-numeric" tone="soft">
                    {lecs.reduce((s, l) => s + l.building_ids.length, 0)}
                  </Text>
                </Button>
                {lecs.map((lec) => {
                  const active = activeLecId === lec.id
                  return (
                    <Button
                      key={lec.id}
                      variant="ghost"
                      data-lec-row=""
                      data-highlighted={hoveredLecId === lec.id && !active ? '' : undefined}
                      onClick={() => onSelectLec(active ? null : lec.id)}
                      onMouseEnter={() => onHoverLec(lec.id)}
                      onMouseLeave={() => onHoverLec(null)}
                      className="group flex h-auto w-full items-center gap-2 rounded-md px-2.5 py-2 text-left transition-[background-color] duration-150 ease-out hover:bg-transparent"
                      style={{
                        background: active ? 'var(--interactive-selected-bg)' : undefined,
                      }}
                    >
                      <span
                        className="h-2 w-2 shrink-0 rounded-full transition-opacity duration-150"
                        style={{ backgroundColor: lec.color, opacity: active ? 1 : 0.5 }}
                      />
                      <Text as="span" size="sm" className="truncate group-hover:text-(--text-default)" tone="soft">
                        {lec.name}
                      </Text>
                      <Text as="span" size="sm" className="text-numeric ml-auto shrink-0" tone="soft">
                        {lec.building_ids.length}
                      </Text>
                    </Button>
                  )
                })}
              </div>
              {onCreateLec && (
                <div className="border-t border-(--border-subtle) p-1.5 pr-2.5">
                  <Button
                    variant="ghost"
                    onClick={onCreateLec}
                    className="flex h-auto w-full items-center justify-center gap-2 rounded-md px-2.5 py-2 transition-[background-color] duration-150 ease-out hover:bg-(--surface-subtle)"
                  >
                    <Plus size={14} aria-hidden />
                    <Text as="span" size="sm" className="font-medium">Create Community</Text>
                  </Button>
                </div>
              )}
            </div>
          )}

          {activeTab === 'templates' && (
            <div className="flex flex-col gap-0">
              <div className="flex items-center gap-2 px-4 pb-2 pt-3.5 pr-12">
                <BookTemplate size={14} className="text-(--text-soft)" />
                <Text as="span" size="sm" className="font-semibold">
                  Templates
                </Text>
              </div>
              <div className="relative isolate flex flex-col gap-0 max-h-100 overflow-y-auto p-1.5 pr-2.5 pt-0">
                <SlidingHighlight items="[data-template-row]" className="rounded-md bg-(--surface-subtle)" />
                {templates.length === 0 ? (
                  <EmptyState
                    variant="dashed"
                    size="compact"
                    icon={<BookTemplate className="size-4" aria-hidden />}
                    title="No templates yet"
                    description="Select buildings and save as template."
                  />
                ) : (
                  templates.map((t) => (
                    <Stack direction="row" gap={3}
                      key={t.id}
                      data-template-row=""
                      align="center"
                      className="group justify-between rounded-md px-2.5 py-2"
                    >
                      <div className="flex flex-col gap-0 min-w-0 flex-1">
                        <Text as="span" size="sm" className="truncate font-medium">
                          {t.name}
                        </Text>
                        <Text as="span" size="sm" className="text-numeric font-medium" tone="soft">
                          {t.buildings.length} building{t.buildings.length !== 1 ? 's' : ''}
                        </Text>
                      </div>
                      <div className="flex gap-1 shrink-0 opacity-0 transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100">
                        <Button
                          variant="ghost"
                          size="icon"
                          onClick={() => onApplyTemplate(t)}
                          className="h-6 w-6 rounded-sm text-(--text-soft)"
                          title="Use template"
                          aria-label={`Use template ${t.name}`}
                        >
                          <Plus size={14} aria-hidden />
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon"
                          onClick={() => onEditTemplate?.(t)}
                          className="h-6 w-6 rounded-sm text-(--text-soft)"
                          title="Edit name or group"
                          aria-label={`Edit template ${t.name}`}
                        >
                          <Pencil size={12} aria-hidden />
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon"
                          onClick={() => onDeleteTemplate(t.id)}
                          className="h-6 w-6 rounded-sm text-(--text-soft)"
                          title="Delete"
                          aria-label={`Delete template ${t.name}`}
                        >
                          <Trash2 size={13} aria-hidden />
                        </Button>
                      </div>
                    </Stack>
                  ))
                )}
              </div>
              {selectedCount >= 1 && (
                <div className="p-2 pt-1">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={onSaveTemplate}
                    className="w-full justify-center rounded-md"
                  >
                    <Text as="span" size="sm">Save selection ({selectedCount})</Text>
                  </Button>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Icon rail — anchored to the SAME top-right corner as the panel, one
          z-level above, so its buttons overlay the panel's top-right edge when
          open. Standalone pill when collapsed; frame dissolves when open. */}
      <div
        className="pointer-events-auto absolute right-2 top-2.5 z-40 isolate flex flex-col gap-0.5 p-0.5"
        style={{
          background: isExpanded ? 'transparent' : PANEL_SURFACE,
          border: isExpanded ? '1px solid transparent' : PANEL_BORDER,
          borderRadius: 'var(--radius-md)',
          transition: `background-color 320ms ${EASE_OUT}, border-color 320ms ${EASE_OUT}`,
        }}
      >
        <SlidingHighlight items="[data-slot=button]:not([aria-pressed=true])" className="rounded-[6px] bg-(--surface-subtle)" />
        {TABS.map(({ id, icon: Icon, label }) => {
          const active = activeTab === id
          return (
            <Button
              key={id}
              variant="ghost"
              size="icon"
              onClick={() => {
                setActiveTab(active ? null : id)
                if (!active) onOpen?.()
              }}
              aria-label={label}
              aria-pressed={active}
              title={label}
              className="flex size-7 items-center justify-center rounded-[6px] transition-[background-color,color] duration-150 ease-out hover:bg-transparent"
              style={{
                // Active + open → accent-tinted; active + closed → solid accent;
                // inactive → muted ghost icon.
                background: active
                  ? isExpanded
                    ? 'var(--interactive-selected-bg)'
                    : 'var(--interactive-primary-bg)'
                  : undefined,
                color: active
                  ? isExpanded
                    ? 'var(--interactive-primary-bg)'
                    : 'var(--interactive-primary-text)'
                  : 'var(--text-muted)',
              }}
            >
              <Icon size={15} />
            </Button>
          )
        })}
      </div>
    </>
  )
}
