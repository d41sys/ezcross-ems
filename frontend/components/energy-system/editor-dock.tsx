'use client'

import { useEffect, useId, useState, type ReactNode } from 'react'
import { BookTemplate, LayoutList, Pencil, Plus, Search, Sparkles, Trash2, Users, Zap } from 'lucide-react'
import { Button, EmptyState, Stack, Text } from '@/components/ui'
import { SlidingHighlight } from '@/components/ui/internal/sliding-highlight'
import { cn } from '@/lib/utils'
import { useEnvironmentTabsStore } from '@/stores/environment-tabs-store'
import { PaletteItems } from './drag-palette'
import type { LECItem } from './lec-filter-panel'
import type { SpatialTemplate } from '@/types/environment-metadata'

type DockTab = 'installed' | 'components' | 'communities' | 'templates' | null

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
  /** Canvas selection dismisses the diagram palette. */
  closeSignal?: number
  /** A tool opened: the page closes whatever else sits in the same corner. */
  onOpen?: () => void
  /** Offer the draggable components: only the diagram view takes a drop. */
  components?: boolean
  /** What is installed on the site: the first tool, opened from its button. Without it the tool is not offered. */
  installed?: ReactNode
  /** Map search uses the existing tool styling and placement. */
  searchOpen?: boolean
  onSearch?: () => void
}

const TABS: Array<{ id: DockTab & string; icon: typeof Users; label: string }> = [
  { id: 'installed', icon: Zap, label: 'Installed' },
  { id: 'components', icon: LayoutList, label: 'Components' },
  { id: 'communities', icon: Users, label: 'Communities' },
  { id: 'templates', icon: BookTemplate, label: 'Templates' },
]

const TOOL = 'flex size-7 items-center justify-center rounded-[6px] transition-[background-color,color] duration-150 ease-out'
const TOOL_IDLE = 'text-(--text-muted) hover:bg-transparent'
const TOOL_ACTIVE = 'bg-(--interactive-selected-bg) text-(--interactive-primary-bg) hover:bg-(--interactive-selected-bg)'
const PANEL_HEADING = 'flex shrink-0 items-center gap-2 px-3.5 pt-3 pb-2'

/** Nonmodal: the canvas stays usable while a tool is open. */
function ToolPanel({
  icon: Icon,
  title,
  id,
  children,
}: {
  icon: typeof Users
  title: string
  id: string
  children: ReactNode
}) {
  return (
    <section
      id={id}
      aria-label={title}
      className="pointer-events-auto flex max-h-full w-64 min-w-0 flex-col overflow-hidden rounded-lg bg-(--surface-bg) shadow-float animate-in fade-in-0 slide-in-from-left-1.5 duration-200 ease-(--ease-out-soft) motion-reduce:animate-none"
    >
      <div className={PANEL_HEADING}>
        <Icon size={14} className="text-(--text-soft)" aria-hidden="true" />
        <Text as="h2" size="sm" weight="semibold">{title}</Text>
      </div>
      {children}
    </section>
  )
}

/**
 * The editor's tools stay in their vertical strip beside the environment navigation.
 * The chosen tool slides out to its right.
 * The AI agent button is the strip's last item; while it is on the page the header hides its own
 * (it looks for `data-slot="editor-tools"`).
 */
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
  components = false,
  installed,
  searchOpen = false,
  onSearch,
}: EditorDockProps) {
  const [activeTab, setActiveTab] = useState<DockTab>(null)
  const panelId = useId()
  const agentOpen = useEnvironmentTabsStore((state) => state.agentOpen)
  const tabs = TABS.filter((tab) => (components || tab.id !== 'components') && (installed || tab.id !== 'installed'))
  // A tool the view no longer offers closes with it.
  const shownTab = tabs.some((tab) => tab.id === activeTab) ? activeTab : null

  useEffect(() => {
    if (closeSignal !== undefined) setActiveTab((tab) => (tab === 'components' ? null : tab)) // eslint-disable-line react-hooks/set-state-in-effect
  }, [closeSignal])

  function close() {
    // The row under the pointer unmounts without a mouseleave, so the map would keep its highlight.
    onHoverLec(null)
    setActiveTab(null)
  }

  return (
    <div
      className="pointer-events-none absolute top-14 right-2.5 bottom-14 left-[calc(var(--side-w,0px)+0.625rem)] z-30 flex items-start gap-2"
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || event.defaultPrevented || !shownTab) return
        event.stopPropagation()
        document.getElementById(`${panelId}-${shownTab}`)?.focus()
        close()
      }}
    >
      <div
        role="toolbar"
        data-slot="editor-tools"
        aria-label="Editor tools"
        aria-orientation="vertical"
        className="pointer-events-auto relative isolate flex shrink-0 flex-col gap-0.5 rounded-md bg-(--surface-bg) p-0.5 shadow-float"
      >
        <SlidingHighlight items="[data-slot=button]:not([aria-pressed=true])" className="rounded-[6px] bg-(--surface-subtle)" />
        {onSearch && (
          <Button
            variant="ghost"
            size="icon"
            aria-label="Search map"
            aria-pressed={searchOpen}
            title="Search map"
            onClick={() => { close(); onSearch() }}
            className={cn(TOOL, searchOpen ? TOOL_ACTIVE : TOOL_IDLE)}
          >
            <Search size={15} aria-hidden="true" />
          </Button>
        )}
        {tabs.map(({ id, icon: Icon, label }) => {
          const active = shownTab === id
          return (
            <Button
              key={id}
              variant="ghost"
              id={`${panelId}-${id}`}
              size="icon"
              onClick={() => {
                close()
                if (!active) {
                  setActiveTab(id)
                  onOpen?.()
                }
              }}
              aria-label={label}
              aria-pressed={active}
              aria-controls={active ? panelId : undefined}
              title={label}
              className={cn(TOOL, active ? TOOL_ACTIVE : TOOL_IDLE)}
            >
              <Icon size={15} aria-hidden="true" />
            </Button>
          )
        })}
        {tabs.length > 0 && <span aria-hidden="true" className="mx-1.5 my-0.5 border-t border-(--border-default)" />}
        <Button
          variant="ghost"
          size="icon"
          onClick={() => window.dispatchEvent(new Event('agent:toggle'))}
          aria-label="Open AI agent"
          aria-pressed={agentOpen}
          title="AI agent"
          className={cn(TOOL, agentOpen ? TOOL_ACTIVE : TOOL_IDLE)}
        >
          <Sparkles size={15} aria-hidden="true" />
        </Button>
      </div>

      {shownTab === 'components' && (
        <ToolPanel icon={LayoutList} title="Components" id={panelId}>
          <PaletteItems />
        </ToolPanel>
      )}

      {shownTab === 'installed' && (
        <ToolPanel icon={Zap} title="Installed" id={panelId}>
          <div className="min-h-0 overflow-y-auto px-3.5 pb-3.5">{installed}</div>
        </ToolPanel>
      )}

      {shownTab === 'communities' && (
        <ToolPanel icon={Users} title="Communities" id={panelId}>
          <div className="relative isolate flex min-h-0 flex-col overflow-y-auto p-1.5 pt-0">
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
              onClick={() => {
                onSelectLec(null)
                close()
              }}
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
                  onClick={() => {
                    onSelectLec(active ? null : lec.id)
                    close()
                  }}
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
            <div className="shrink-0 border-t border-(--border-subtle) p-1.5">
              <Button
                variant="ghost"
                onClick={() => {
                  close()
                  onCreateLec()
                }}
                className="flex h-auto w-full items-center justify-center gap-2 rounded-md px-2.5 py-2 transition-[background-color] duration-150 ease-out hover:bg-(--surface-subtle)"
              >
                <Plus size={14} aria-hidden />
                <Text as="span" size="sm" className="font-medium">Create community</Text>
              </Button>
            </div>
          )}
        </ToolPanel>
      )}

      {shownTab === 'templates' && (
        <ToolPanel icon={BookTemplate} title="Templates" id={panelId}>
          <div className="relative isolate flex min-h-0 flex-col overflow-y-auto p-1.5 pt-0">
            <SlidingHighlight items="[data-template-row]" className="rounded-md bg-(--surface-subtle)" />
            {templates.length === 0 ? (
              <EmptyState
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
                      onClick={() => {
                        close()
                        onApplyTemplate(t)
                      }}
                      className="h-6 w-6 rounded-sm text-(--text-soft)"
                      title="Use template"
                      aria-label={`Use template ${t.name}`}
                    >
                      <Plus size={14} aria-hidden />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      onClick={() => {
                        close()
                        onEditTemplate?.(t)
                      }}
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
            <div className="shrink-0 p-2 pt-1">
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  close()
                  onSaveTemplate()
                }}
                className="w-full justify-center rounded-md"
              >
                <Text as="span" size="sm">Save selection ({selectedCount})</Text>
              </Button>
            </div>
          )}
        </ToolPanel>
      )}
    </div>
  )
}
