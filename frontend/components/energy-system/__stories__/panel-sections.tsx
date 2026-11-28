'use client'

import type { ReactNode } from 'react'
import type { StoryObj } from '@storybook/nextjs-vite'
import { fn, screen, userEvent, within } from 'storybook/test'
import { Text } from '@/components/ui'
import type { Suggestion } from '@/lib/spatial-suggestions'
import { cn } from '@/lib/utils'
import { AssetCards } from '../asset-cards'
import { CreateLecButton } from '../create-lec-button'
import { CreateLecDialog } from '../create-lec-dialog'
import { EdgePropertiesPanel } from '../edge-properties-panel'
import { EditTemplateDialog } from '../edit-template-dialog'
import { EnvironmentEditorToolbar } from '../environment-editor-toolbar'
import { LECFilterPanel } from '../lec-filter-panel'
import { PropertiesPanel } from '../properties-panel'
import { RenameEnvironmentDialog } from '../rename-environment-dialog'
import { SaveTemplateDialog } from '../save-template-dialog'
import { ScenarioPanel } from '../scenarios/scenario-panel'
import { SuggestionPanel } from '../suggestion-panel'
import { TemplateLibrary } from '../template-library'
import type { Scenario, SimulationResult } from '../types'
import { LEC_ITEMS, TEMPLATES } from '../__fixtures__/editor-chrome'
import { BUILDINGS, ENVIRONMENT_ID, LECS, NODE_STATES, SYSTEM_CONFIG } from '../__fixtures__/energy-system'

/*
 * Storybook sections for the energy-system inspector panels, floating docks,
 * scenario comparison, editor toolbar and dialogs. Composed by
 * `energy-system.stories.tsx` (owned by the canvas agent): the `*Section`
 * components go on the Overview page; `panelStories` are the extra stories for
 * states that cannot coexist on one page (open modals) and every former `play`.
 */

// ── Fixtures ────────────────────────────────────────────────────────────────

const HOURS = Array.from({ length: 25 }, (_, h) => h)
/** Clear-sky PV bell curve peaking at 13:00 for a 180 kWp array. */
const PV_24H = HOURS.map((h) => Math.round(Math.max(0, Math.sin(((h - 6) / 14) * Math.PI)) * 142))
const LOAD_24H = HOURS.map((h) => Math.round(95 + 40 * Math.sin(((h - 7) / 24) * 2 * Math.PI) + (h >= 17 && h <= 20 ? 35 : 0)))

function result(overrides: Partial<SimulationResult>): SimulationResult {
  return {
    status: 'success',
    annual_pv_kwh: 0,
    annual_bess_cycles: 0,
    grid_import_kwh: 1_020_000,
    grid_export_kwh: 0,
    heat_pump_heat_kwh: 0,
    boiler_heat_kwh: 412_000,
    self_sufficiency_pct: 0,
    self_consumption_pct: 0,
    bess_soc_24h: HOURS.map(() => 0),
    pv_power_24h: HOURS.map(() => 0),
    load_power_24h: LOAD_24H,
    grid_power_24h: LOAD_24H,
    ...overrides,
  }
}

const BASELINE: Scenario = {
  id: 'sc-baseline',
  name: 'Baseline (grid + gas)',
  hasPv: false,
  hasBess: false,
  hasHeatPump: false,
  hasBoiler: true,
  nodeStates: NODE_STATES,
  running: false,
  result: result({}),
}

const PV_BESS: Scenario = {
  id: 'sc-pv-bess',
  name: 'PV 180 kWp + BESS 215 kWh',
  hasPv: true,
  hasBess: true,
  hasHeatPump: false,
  hasBoiler: true,
  nodeStates: NODE_STATES,
  running: false,
  result: result({
    annual_pv_kwh: 171_400,
    annual_bess_cycles: 286,
    grid_import_kwh: 812_300,
    grid_export_kwh: 18_900,
    self_sufficiency_pct: 41.2,
    self_consumption_pct: 88.9,
    bess_soc_24h: HOURS.map((h) => Math.round(h < 9 ? 30 - h * 1.5 : h < 15 ? 20 + (h - 9) * 11 : Math.max(20, 86 - (h - 15) * 7))),
    pv_power_24h: PV_24H,
    grid_power_24h: LOAD_24H.map((load, h) => load - PV_24H[h]),
  }),
}

const ELECTRIFIED: Scenario = {
  id: 'sc-electrified',
  name: 'Full electrification (HP)',
  hasPv: true,
  hasBess: true,
  hasHeatPump: true,
  hasBoiler: false,
  nodeStates: NODE_STATES,
  running: false,
  result: result({
    annual_pv_kwh: 171_400,
    annual_bess_cycles: 331,
    grid_import_kwh: 944_700,
    grid_export_kwh: 6_200,
    heat_pump_heat_kwh: 398_500,
    boiler_heat_kwh: 0,
    self_sufficiency_pct: 36.8,
    self_consumption_pct: 96.4,
    bess_soc_24h: HOURS.map((h) => Math.round(h < 10 ? 25 : h < 15 ? 25 + (h - 10) * 12 : Math.max(20, 85 - (h - 15) * 8))),
    pv_power_24h: PV_24H,
  }),
}

const SUGGESTIONS: Suggestion[] = [
  {
    id: 'unconnected-106',
    type: 'validation',
    severity: 'error',
    title: 'Kantoor Stadsring is not connected',
    description: 'Building has no cable to the LV feeder and is excluded from the power flow.',
    nodeIds: ['building-106'],
    action: { label: 'Connect to De Horizon (85 m)', type: 'connect', sourceId: 'building-104', targetId: 'building-106' },
  },
  {
    id: 'long-cable-105',
    type: 'warning',
    severity: 'warning',
    title: 'Long LV cable (1.8 km)',
    description: 'Voltage drop on the Hoef feeder may exceed 5 % at the 320 kWp PV peak.',
    nodeIds: ['building-105'],
  },
  {
    id: 'nearby-101-102',
    type: 'connection',
    severity: 'info',
    title: 'Nearby buildings',
    description: 'Rijwoningen A and De Laak are 85 m apart — share the BESS via a direct cable.',
    nodeIds: ['building-101', 'building-102'],
    action: { label: 'Connect (85 m)', type: 'connect', sourceId: 'building-101', targetId: 'building-102' },
  },
]

const TOPOLOGY = {
  hasPv: SYSTEM_CONFIG.hasPv,
  hasBess: SYSTEM_CONFIG.hasBess,
  hasHeatPump: SYSTEM_CONFIG.hasHeatPump,
  hasBoiler: SYSTEM_CONFIG.hasBoiler,
}

const TOOLBAR_HANDLERS = {
  tabs: null,
  environments: [
    { id: 1, name: 'Amersfoort Vathorst' },
    { id: 2, name: 'Göteborg Hammarkullen' },
  ],
  currentId: 1,
  onEnvironmentSelect: fn(),
  onSearchOpen: fn(),
  onRunPanelToggle: fn(),
  onVisualizationOpen: fn(),
  onCompareRunsOpen: fn(),
  onStatusToggle: fn(),
  onRename: fn(),
  onImportMetadata: fn(),
  onExportMetadata: fn(),
  onDelete: fn(),
}

/** mockApi for CreateLecDialog submit (create LEC + attach buildings). */
const CREATE_LEC_API = {
  [`/environments/${ENVIRONMENT_ID}/lecs`]: LECS[0],
  '/lecs/7/buildings': LECS[0],
}

// ── Layout helpers ──────────────────────────────────────────────────────────

export function Section({ title, description, children }: { title: string; description: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <Text variant="eyebrow">{title}</Text>
        <Text size="sm" tone="soft" leading="relaxed">{description}</Text>
      </div>
      {children}
    </section>
  )
}

/** Labelled state frame. `translateZ(0)` scopes the `fixed` floating docks to the frame. */
export function State({ label, className, children }: { label: string; className?: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <Text size="xs" tone="muted" className="whitespace-nowrap">{label}</Text>
      <div
        className={cn(
          'relative overflow-hidden rounded-lg border border-(--border-default) bg-(--surface-canvas) [transform:translateZ(0)]',
          className,
        )}
      >
        {children}
      </div>
    </div>
  )
}

// ── Overview sections ───────────────────────────────────────────────────────

/** Node + connection inspectors (docked side panels). */
export function InspectorSection() {
  const panel = { onClose: fn(), onChange: fn(), onToggle: fn(), onUploadFile: fn() }
  const edge = { edgeId: 'custom-101-102', onCableTypeChange: fn(), onMaxCapacityChange: fn(), onDelete: fn(), onClose: fn() }
  return (
    <Section
      title="Inspectors"
      description="Docked property panels for the selected asset or connection: rename, enable/disable, description, typed numeric fields with units, CSV profile upload."
    >
      <div className="grid grid-cols-[repeat(auto-fill,minmax(22rem,1fr))] gap-4">
        <State label="Solar PV · profile uploaded" className="h-[420px] p-3">
          <PropertiesPanel
            {...panel}
            nodeId="pv"
            nodeKind="pvNode"
            nodeLabel="Rooftop PV"
            state={{ ...NODE_STATES.pv, pv_file_name: 'amersfoort_pv_2025_15min.csv' }}
          />
        </State>
        <State label="Battery · collapsed fields" className="h-[420px] p-3">
          <PropertiesPanel {...panel} nodeId="bess" nodeKind="bessNode" nodeLabel="Community BESS" state={NODE_STATES.bess} />
        </State>
        <State label="Heat pump · disabled" className="h-[420px] p-3">
          <PropertiesPanel
            {...panel}
            nodeId="heatPump"
            nodeKind="heatPumpNode"
            nodeLabel="Air-source heat pump"
            state={{ ...NODE_STATES.heatPump, enabled: false, description: 'Deferred to phase 2 — excluded from this scenario.' }}
          />
        </State>
        <div className="flex flex-col gap-4">
          <State label="Connection · underground cable" className="p-3">
            <EdgePropertiesPanel
              {...edge}
              sourceName="Vathorst Rijwoningen A"
              targetName="Appartementen De Laak"
              distance_meters={85}
              cable_type="underground"
              max_capacity_kw={250}
            />
          </State>
          <State label="Connection · not yet measured" className="p-3">
            <EdgePropertiesPanel {...edge} sourceName="Transformer VZ-03" targetName="Logistiek Centrum Hoef" />
          </State>
        </div>
      </div>
    </Section>
  )
}

/** Guided-planner asset cards (grid + toggleable assets). */
export function AssetCardsSection() {
  const handlers = { onToggle: fn(), onChange: fn(), onSelect: fn() }
  return (
    <Section title="Asset cards" description="Guided-planner side rail: one card per asset with an enable switch and its key sizing field.">
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <State label="Battery selected" className="flex h-[640px] justify-end">
          <AssetCards {...handlers} topology={TOPOLOGY} nodeStates={NODE_STATES} selectedNodeId="bess" />
        </State>
        <State label="Battery + boiler disabled" className="flex h-[640px] justify-end">
          <AssetCards
            {...handlers}
            topology={TOPOLOGY}
            nodeStates={{ ...NODE_STATES, bess: { ...NODE_STATES.bess, enabled: false }, boiler: { ...NODE_STATES.boiler, enabled: false } }}
            selectedNodeId={null}
          />
        </State>
        <State label="Grid only (baseline)" className="flex h-[640px] justify-end">
          <AssetCards
            {...handlers}
            topology={{ hasPv: false, hasBess: false, hasHeatPump: false, hasBoiler: false }}
            nodeStates={NODE_STATES}
            selectedNodeId={null}
          />
        </State>
      </div>
    </Section>
  )
}

/** Communities filter, add-LEC trigger and network-health dock. */
export function CanvasDocksSection() {
  const lec = { hoveredLecId: null, onToggleCollapse: fn(), onHoverLec: fn(), onSelectLec: fn() }
  const suggestion = { onApply: fn(), onDismiss: fn() }
  return (
    <Section
      title="Canvas docks"
      description="Floating canvas chrome: the communities filter (expanded, active, collapsed), the Add LEC trigger and the structure-summary dock with suggestions."
    >
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
        <State label="Communities · all buildings" className="h-[400px]">
          <LECFilterPanel {...lec} lecs={LEC_ITEMS} activeLecId={null} isCollapsed={false} />
        </State>
        <State label="Communities · active + hovered" className="h-[400px]">
          <LECFilterPanel {...lec} lecs={LEC_ITEMS} activeLecId={7} hoveredLecId={8} isCollapsed={false} />
        </State>
        <State label="Communities · collapsed" className="h-[400px]">
          <LECFilterPanel {...lec} lecs={LEC_ITEMS} activeLecId={7} isCollapsed />
        </State>
        <State label="No communities yet" className="h-[400px]">
          <CreateLecButton onCreateLec={fn()} />
        </State>
      </div>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <State label="Structure summary · 3 suggestions (click the lightbulb)" className="flex h-[320px] items-end p-6">
          <SuggestionPanel {...suggestion} suggestions={SUGGESTIONS} summary={{ buildingCount: 6, lecCount: 2, totalCapacityKw: 1630 }} />
        </State>
        <State label="Structure summary · healthy network" className="flex h-[320px] items-end p-6">
          <SuggestionPanel {...suggestion} suggestions={[]} summary={{ buildingCount: 4, lecCount: 1, totalCapacityKw: 630 }} />
        </State>
      </div>
    </Section>
  )
}

/** Editor top bar (title, lifecycle badge, environment switcher, search, actions). */
export function ToolbarSection() {
  return (
    <Section title="Editor toolbar" description="Document identity with lifecycle status badge, the environment switcher, search, New run and the action menu.">
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <State label="Draft" className="h-[80px]">
          <EnvironmentEditorToolbar {...TOOLBAR_HANDLERS} title="Amersfoort Vathorst" status="draft" runPanelOpen={false} updatingStatus={false} />
        </State>
        <State label="Published · run panel open" className="h-[80px]">
          <EnvironmentEditorToolbar {...TOOLBAR_HANDLERS} title="Göteborg Hammarkullen" status="published" currentId={2} runPanelOpen updatingStatus={false} />
        </State>
        <State label="Publishing (saving)" className="h-[80px]">
          <EnvironmentEditorToolbar {...TOOLBAR_HANDLERS} title="Leuven Kessel-Lo" status="draft" runPanelOpen={false} updatingStatus />
        </State>
        <State label="Long title truncates" className="h-[80px]">
          <EnvironmentEditorToolbar
            {...TOOLBAR_HANDLERS}
            title="Amersfoort Vathorst — Zuid LEC phase 2 with shared BESS and collective heat pumps"
            status="draft"
            runPanelOpen={false}
            updatingStatus={false}
          />
        </State>
      </div>
    </Section>
  )
}

/** Template library rail. */
export function TemplateLibrarySection() {
  const handlers = { onApplyTemplate: fn(), onDeleteTemplate: fn(), onClose: fn() }
  return (
    <Section title="Template library" description="Saved building and layout templates, grouped by tab, with an empty state per group.">
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <State label="Building templates" className="flex h-[480px] justify-end">
          <TemplateLibrary {...handlers} templates={TEMPLATES} />
        </State>
        <State label="No templates yet" className="flex h-[480px] justify-end">
          <TemplateLibrary {...handlers} templates={[]} />
        </State>
      </div>
    </Section>
  )
}

/** Scenario comparison (cards, ChartCards, framed metrics table). */
export function ScenariosSection() {
  const handlers = { onRun: fn(), onRunAll: fn(), onDelete: fn() }
  return (
    <Section
      title="Scenarios"
      description="Saved configurations with run state and KPIs; with two or more results the comparison charts and the metrics table appear."
    >
      <State label="Three scenarios compared" className="h-[1320px]">
        <ScenarioPanel {...handlers} scenarios={[BASELINE, PV_BESS, ELECTRIFIED]} />
      </State>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <State label="Running · failed" className="h-[560px]">
          <ScenarioPanel
            {...handlers}
            scenarios={[
              { ...PV_BESS, running: true, result: null },
              {
                ...ELECTRIFIED,
                result: { ...ELECTRIFIED.result!, status: 'error', message: 'Solver infeasible: heat demand exceeds heat pump capacity in hour 7.' },
              },
            ]}
          />
        </State>
        <State label="Not run yet" className="h-[560px]">
          <ScenarioPanel {...handlers} scenarios={[{ ...PV_BESS, result: null }]} />
        </State>
        <State label="Empty" className="h-[560px]">
          <ScenarioPanel {...handlers} scenarios={[]} />
        </State>
      </div>
    </Section>
  )
}

// ── Plays (former per-component story plays) ────────────────────────────────

async function fillCreateLecForm() {
  await userEvent.type(await screen.findByLabelText('Community Name'), 'Vathorst Noord LEC')
  await userEvent.click(screen.getByRole('checkbox', { name: 'Supermarkt Vathorst' }))
  await userEvent.click(screen.getByRole('checkbox', { name: 'Basisschool De Horizon' }))
}

async function submitCreateLec() {
  await fillCreateLecForm()
  await userEvent.click(screen.getByRole('button', { name: 'Create' }))
}

// ── Extra stories (open modals + interactive states) ────────────────────────

const createLecDialog = () => (
  <CreateLecDialog open envId={ENVIRONMENT_ID} token="storybook-token" buildings={BUILDINGS} onClose={fn()} onSuccess={fn()} />
)

/**
 * Stories the feature file re-exports verbatim, e.g.
 * `export const CreateLecValidationError = panelStories.CreateLecValidationError`.
 */
export const panelStories = {
  /** Former CreateLecDialog/BuildingsSelected. */
  CreateLecBuildingsSelected: {
    render: createLecDialog,
    parameters: { mockApi: CREATE_LEC_API },
    play: fillCreateLecForm,
  },
  /** Former CreateLecDialog/ValidationError: submitting without a name shows the inline error. */
  CreateLecValidationError: {
    render: createLecDialog,
    parameters: { mockApi: CREATE_LEC_API },
    play: async () => {
      await userEvent.click(await screen.findByRole('button', { name: 'Create' }))
    },
  },
  /** Former CreateLecDialog/Submitting. */
  CreateLecSubmitting: {
    render: createLecDialog,
    parameters: { mockApi: CREATE_LEC_API, apiPending: true },
    play: submitCreateLec,
  },
  /** Former CreateLecDialog/ServerError. */
  CreateLecServerError: {
    render: createLecDialog,
    parameters: {
      mockApi: {
        [`/environments/${ENVIRONMENT_ID}/lecs`]: { status: 500, body: { detail: 'Transformer capacity exceeds feeder VZ-03 rating (630 kVA).' } },
      },
    },
    play: submitCreateLec,
  },
  /** Former SaveTemplateDialog/Named. */
  SaveTemplateNamed: {
    render: () => <SaveTemplateDialog open onClose={fn()} onSave={fn()} />,
    play: async () => {
      await userEvent.type(await screen.findByLabelText('Template name'), 'Retail cluster with shared BESS')
    },
  },
  /** Edit an existing layout template (open modal). */
  EditTemplate: {
    render: () => <EditTemplateDialog template={TEMPLATES[1]} onClose={fn()} onSave={fn()} />,
  },
  /** Rename the environment while the save is in flight (open modal). */
  RenameEnvironmentSaving: {
    render: () => <RenameEnvironmentDialog open currentName="Amersfoort Vathorst" isSaving onClose={fn()} onSave={fn()} />,
  },
  /** Former TemplateLibrary/LayoutTemplates. */
  TemplateLibraryLayouts: {
    render: () => (
      <div className="flex h-[560px] justify-end">
        <TemplateLibrary templates={TEMPLATES} onApplyTemplate={fn()} onDeleteTemplate={fn()} onClose={fn()} />
      </div>
    ),
    play: async ({ canvasElement }) => {
      await userEvent.click(within(canvasElement).getByRole('tab', { name: 'Layouts' }))
    },
  },
} satisfies Record<string, StoryObj>
