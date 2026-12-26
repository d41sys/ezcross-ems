'use client'

import { useEffect, useId, useState, type ReactNode } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'
import {
  AgentWorkbenchIcon,
  BoltWorkbenchIcon,
  Button,
  CommunityEnvIcon,
  ComponentsPaletteIcon,
  EditWorkbenchIcon,
  EmptyState,
  PlusWorkbenchIcon,
  SearchWorkbenchIcon,
  SlidingHighlight,
  Stack,
  TemplatesWorkbenchIcon,
  Text,
  TrashWorkbenchIcon,
  type WorkbenchIcon,
} from '@/components/ui'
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

const TABS: Array<{ id: DockTab & string; icon: WorkbenchIcon; label: string }> = [
  { id: 'installed', icon: BoltWorkbenchIcon, label: 'Installed' },
  { id: 'components', icon: ComponentsPaletteIcon, label: 'Components' },
  { id: 'communities', icon: CommunityEnvIcon, label: 'Communities' },
  { id: 'templates', icon: TemplatesWorkbenchIcon, label: 'Templates' },
]

const TOOL =
  'flex size-7 items-center justify-center rounded-[6px] border transition-[background-color,border-color,color] duration-150 ease-out focus:outline-none focus-visible:ring-1 focus-visible:ring-(--focus-ring) focus-visible:ring-offset-0 [&_svg]:size-3.5'
const TOOL_IDLE = 'border-transparent text-(--text-muted) hover:bg-transparent hover:text-(--text-default)'
const TOOL_ACTIVE = 'border-(--interactive-selected-border) bg-(--interactive-selected-bg) text-(--accent-text) hover:bg-(--interactive-selected-bg)'
const PANEL_HEADING = 'flex shrink-0 items-center gap-2 border-b border-(--border-subtle) px-3.5 py-2.5'
const PANEL_EASE = [0.16, 1, 0.3, 1] as const

/** Nonmodal: the canvas stays usable while a tool is open. Zooms out smoothly from the tool strip. */
function ToolPanel({
  icon: Icon,
  title,
  id,
  children,
}: {
  icon: WorkbenchIcon
  title: string
  id: string
  children: ReactNode
}) {
  const reduceMotion = useReducedMotion()
  return (
    <motion.section
      id={id}
      aria-label={title}
      initial={reduceMotion ? false : { opacity: 0, scale: 0.92, x: -6 }}
      animate={{ opacity: 1, scale: 1, x: 0 }}
      exit={reduceMotion ? { opacity: 0 } : { opacity: 0, scale: 0.92, x: -6 }}
      transition={reduceMotion ? { duration: 0 } : { duration: 0.16, ease: PANEL_EASE }}
      style={{ transformOrigin: '0 0' }}
      className="pointer-events-auto flex max-h-full w-64 min-w-0 flex-col overflow-hidden rounded-xl border border-(--border-default) bg-(--surface-bg) shadow-none will-change-[transform,opacity]"
    >
      <div className={PANEL_HEADING}>
        <Icon className="size-3.5 text-(--accent-text)" aria-hidden="true" />
        <Text as="h2" size="xs" weight="semibold">{title}</Text>
      </div>
      {children}
    </motion.section>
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
        className="pointer-events-auto relative isolate flex shrink-0 flex-col gap-[2px] rounded-[9px] border border-(--border-default) bg-(--surface-bg) p-[2px] shadow-none"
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
            <SearchWorkbenchIcon aria-hidden="true" />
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
              <Icon aria-hidden="true" />
            </Button>
          )
        })}
        {tabs.length > 0 && <span aria-hidden="true" className="mx-1.5 my-0.5 border-t border-(--border-subtle)" />}
        <Button
          variant="ghost"
          size="icon"
          onClick={() => window.dispatchEvent(new Event('agent:toggle'))}
          aria-label="Open AI agent"
          aria-pressed={agentOpen}
          title="AI agent"
          className={cn(TOOL, agentOpen ? TOOL_ACTIVE : TOOL_IDLE)}
        >
          <AgentWorkbenchIcon aria-hidden="true" />
        </Button>
      </div>

      <AnimatePresence mode="wait">
        {shownTab === 'components' ? (
          <ToolPanel key="components" icon={ComponentsPaletteIcon} title="Components" id={panelId}>
            <PaletteItems />
          </ToolPanel>
        ) : shownTab === 'installed' ? (
          <ToolPanel key="installed" icon={BoltWorkbenchIcon} title="Installed" id={panelId}>
            <div className="min-h-0 overflow-y-auto px-3.5 py-3">{installed}</div>
          </ToolPanel>
        ) : shownTab === 'communities' ? (
          <ToolPanel key="communities" icon={CommunityEnvIcon} title="Communities" id={panelId}>
            <div className="relative isolate flex min-h-0 flex-col gap-0.5 overflow-y-auto p-2">
              {/* One gliding box: it rests on the selected row, and goes to the row under the pointer
                  or the one whose buildings are hovered on the map (`data-highlighted`). */}
              <SlidingHighlight
                active="[data-lec-row][data-highlighted]"
                items="[data-lec-row]"
                className={cn(
                  'rounded-[6px] bg-(--surface-subtle)',
                  hoveredLecId === null && 'data-[resting]:bg-(--interactive-selected-bg)',
                )}
              />
              <Button
                variant="ghost"
                data-lec-row=""
                data-highlighted={hoveredLecId === null && activeLecId === null ? '' : undefined}
                aria-pressed={activeLecId === null}
                onClick={() => {
                  onSelectLec(null)
                  close()
                }}
                onMouseEnter={() => onHoverLec(null)}
                onMouseLeave={() => onHoverLec(null)}
                className="flex h-auto w-full items-center justify-between rounded-[6px] px-2.5 py-1.5 text-left transition-[background-color] duration-150 ease-out hover:bg-transparent active:scale-100"
              >
                <Text as="span" size="xs" className={cn('font-medium', activeLecId === null && 'text-(--accent-text)')}>All</Text>
                <Text as="span" size="xs" className="text-numeric" tone="soft">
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
                    data-highlighted={(hoveredLecId ?? activeLecId) === lec.id ? '' : undefined}
                    aria-pressed={active}
                    onClick={() => {
                      onSelectLec(active ? null : lec.id)
                      close()
                    }}
                    onMouseEnter={() => onHoverLec(lec.id)}
                    onMouseLeave={() => onHoverLec(null)}
                    className="group flex h-auto w-full items-center gap-2 rounded-[6px] px-2.5 py-1.5 text-left transition-[background-color] duration-150 ease-out hover:bg-transparent active:scale-100"
                  >
                    <span
                      className="h-2 w-2 shrink-0 rounded-full transition-opacity duration-150"
                      style={{ backgroundColor: lec.color, opacity: active ? 1 : 0.5 }}
                    />
                    <Text
                      as="span"
                      size="xs"
                      className={cn('truncate', active ? 'font-medium text-(--accent-text)' : 'text-(--text-soft) group-hover:text-(--text-default)')}
                    >
                      {lec.name}
                    </Text>
                    <Text as="span" size="xs" className="text-numeric ml-auto shrink-0" tone="soft">
                      {lec.building_ids.length}
                    </Text>
                  </Button>
                )
              })}
            </div>
            {onCreateLec && (
              <div className="shrink-0 border-t border-(--border-subtle) p-2">
                <Button
                  variant="ghost"
                  onClick={() => {
                    close()
                    onCreateLec()
                  }}
                  className="flex h-7 w-full items-center justify-center gap-1.5 rounded-[6px] px-2.5 transition-[background-color] duration-150 ease-out hover:bg-(--surface-subtle) [&_svg]:size-3.5"
                >
                  <PlusWorkbenchIcon aria-hidden="true" />
                  <Text as="span" size="xs" className="font-medium">Create community</Text>
                </Button>
              </div>
            )}
          </ToolPanel>
        ) : shownTab === 'templates' ? (
          <ToolPanel key="templates" icon={TemplatesWorkbenchIcon} title="Templates" id={panelId}>
            <div className="relative isolate flex min-h-0 flex-col gap-0.5 overflow-y-auto p-2">
              <SlidingHighlight items="[data-template-row]" className="rounded-[6px] bg-(--surface-subtle)" />
              {templates.length === 0 ? (
                <EmptyState
                  size="compact"
                  icon={<TemplatesWorkbenchIcon className="size-4" aria-hidden="true" />}
                  title="No templates yet"
                  description="Select buildings and save as template."
                />
              ) : (
                templates.map((t) => (
                  <Stack direction="row" gap={3}
                    key={t.id}
                    data-template-row=""
                    align="center"
                    className="group justify-between rounded-[6px] px-2.5 py-1.5"
                  >
                    <div className="flex min-w-0 flex-1 flex-col gap-0">
                      <Text as="span" size="xs" className="truncate font-medium">
                        {t.name}
                      </Text>
                      <Text as="span" variant="caption" className="text-numeric" tone="muted">
                        {t.buildings.length} building{t.buildings.length !== 1 ? 's' : ''}
                      </Text>
                    </div>
                    <div className="pointer-events-none flex shrink-0 gap-0.5 opacity-0 transition-opacity duration-150 group-focus-within:pointer-events-auto group-focus-within:opacity-100 group-hover:pointer-events-auto group-hover:opacity-100 motion-reduce:transition-none [@media(hover:none)]:pointer-events-auto [@media(hover:none)]:opacity-100">
                      <Button
                        variant="ghost"
                        size="icon"
                        onClick={() => {
                          close()
                          onApplyTemplate(t)
                        }}
                        className="size-6 rounded-[5px] text-(--text-soft) [&_svg]:size-3.5"
                        title="Use template"
                        aria-label={`Use template ${t.name}`}
                      >
                        <PlusWorkbenchIcon aria-hidden="true" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        onClick={() => {
                          close()
                          onEditTemplate?.(t)
                        }}
                        className="size-6 rounded-[5px] text-(--text-soft) [&_svg]:size-3"
                        title="Edit name or group"
                        aria-label={`Edit template ${t.name}`}
                      >
                        <EditWorkbenchIcon aria-hidden="true" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        onClick={() => onDeleteTemplate(t.id)}
                        className="size-6 rounded-[5px] text-(--text-soft) hover:bg-(--danger-surface) hover:text-(--danger-foreground) [&_svg]:size-3.5"
                        title="Delete"
                        aria-label={`Delete template ${t.name}`}
                      >
                        <TrashWorkbenchIcon aria-hidden="true" />
                      </Button>
                    </div>
                  </Stack>
                ))
              )}
            </div>
            {selectedCount >= 1 && (
              <div className="shrink-0 border-t border-(--border-subtle) p-2">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    close()
                    onSaveTemplate()
                  }}
                  className="w-full justify-center rounded-[6px]"
                >
                  <Text as="span" size="xs">Save selection ({selectedCount})</Text>
                </Button>
              </div>
            )}
          </ToolPanel>
        ) : null}
      </AnimatePresence>
    </div>
  )
}
