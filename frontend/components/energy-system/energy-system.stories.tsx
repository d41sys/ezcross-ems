import type { Asset } from '@/lib/api'
import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import type { Edge, Node } from '@xyflow/react'
import { useState, type MouseEvent, type ReactNode } from 'react'
import { expect, fireEvent, fn, screen, userEvent, within } from 'storybook/test'
import { Text } from '@/components/ui'
import { AlignmentGuides } from './alignment-guides'
import { CanvasContextMenu } from './canvas-context-menu'
import { EdgeContextMenu } from './edge-context-menu'
import { EditorDock } from './editor-dock'
import { EnergySystemFlow } from './energy-system-flow'
import { FloatingCanvasToolbar } from './floating-canvas-toolbar'
import { buildGuidedEdges, buildNodes } from './flow-builders'
import { ZONE_DEFS } from './flow-constants'
import type { FlowLec } from './flow-types'
import { MultiSelectToolbar } from './multi-select-toolbar'
import { NetworkTreeView } from './network-tree-view'
import { NodeContextMenu } from './node-context-menu'
import { OneLineDiagram, type OneLineDiagramAsset } from './one-line-diagram'
import { FlowCanvas } from './__fixtures__/flow-canvas'
import { LEC_ITEMS, TEMPLATES } from './__fixtures__/editor-chrome'
import {
  ASSETS,
  BUILDINGS,
  FLOW_LECS,
  GRID_CANVAS_STATE,
  LECS,
  LIVE_SNAPSHOT,
  SYSTEM_CONFIG,
  makeNodeData,
  noop,
} from './__fixtures__/energy-system'
import {
  AssetCardsSection,
  CanvasDocksSection,
  InspectorSection,
  ScenariosSection,
  Section,
  State,
  TemplateLibrarySection,
  ToolbarSection,
  panelStories,
} from './__stories__/panel-sections'

// ── Fixtures ────────────────────────────────────────────────────────────────

const GRID_LECS: FlowLec[] = LECS.map((lec) => ({
  id: lec.id,
  name: lec.name,
  building_ids: lec.building_ids,
  transformer_capacity_kw: lec.transformer_capacity_kw,
}))

const GRID_STATE_WITH_CABLE = {
  ...GRID_CANVAS_STATE,
  customEdges: [
    {
      id: 'custom-101-102',
      source: 'building-101',
      sourceHandle: 'right',
      target: 'building-102',
      targetHandle: 'left',
      distance_meters: 85,
      cable_type: 'underground' as const,
      voltage_level: 0.4,
      max_capacity_kw: 250,
    },
  ],
}

const flowHandlers = {
  onNodeSelect: fn(),
  onNodeContextMenu: fn(),
  onNodePositionChange: fn(),
  onNodeSizeChange: fn(),
  onCustomEdgeCreate: fn(),
  onCustomEdgeDelete: fn(),
  onNodesDelete: fn(),
  onOpenBuilding: fn(),
  onToggleBuildingExpanded: fn(),
  onNodeDoubleClick: fn(),
  onAddBuildingAtPosition: fn(),
  onCreateLec: fn(),
  onOrganizeGrid: fn(),
  onOpenTemplates: fn(),
  onDropNode: fn(),
  onSelectionChange: fn(),
  onPaneClick: fn(),
}

function at(id: string, type: string, x: number, y: number, data: Record<string, unknown>, selected = false): Node {
  return { id, type, position: { x, y }, data, selected }
}

const SUPERMARKET = makeNodeData('buildingNode', {
  label: 'Supermarkt Vathorst',
  buildingId: 103,
  buildingType: 'commercial retail',
  floorAreaM2: 2100,
  elec_demand_kw: 34.8,
  heat_demand_kw: 13.2,
  connectedToNetwork: true,
  assetBadges: ['PV', 'BESS', 'EV'],
  assetRows: [
    { label: 'PV', value: '150 kW' },
    { label: 'BESS', value: '215 kWh · 100 kW' },
    { label: 'EV', value: '44 kW' },
  ],
})

/** Asset nodes on the NodeShell: default · live · selected · disabled. */
const ASSET_NODES: Node[] = [
  at('pv', 'pvNode', 0, 0, makeNodeData('pvNode', { capacity_kw: 180 })),
  at('pv-live', 'pvNode', 240, 0, makeNodeData('pvNode', { capacity_kw: 180, live_data_available: true, live_pv_generation_kw: 126.4 }), true),
  at('bess', 'bessNode', 480, 0, makeNodeData('bessNode', { capacity_kw: 100, storage_kwh: 215 })),
  at('bess-live', 'bessNode', 720, 0, makeNodeData('bessNode', { capacity_kw: 100, storage_kwh: 215, live_data_available: true, live_battery_soc_pct: 68 })),
  at('hp', 'heatPumpNode', 0, 150, makeNodeData('heatPumpNode', { capacity_kw: 60, efficiency: 3.8 })),
  at('boiler', 'boilerNode', 240, 150, makeNodeData('boilerNode', { capacity_kw: 120, efficiency: 92, enabled: false })),
  at('elec', 'electricityDemandNode', 480, 150, makeNodeData('electricityDemandNode', { label: 'Electricity demand', power_contract_kw: 145, live_data_available: true, live_building_demand_kw: 138.2 })),
  at('heat', 'heatDemandNode', 720, 150, makeNodeData('heatDemandNode', { label: 'Space heating + DHW', heat_demand_kw: 95 })),
  at('feeder', 'feederNode', 0, 300, makeNodeData('feederNode', { label: 'Feeder VZ-03' })),
  at('lec', 'lecNode', 240, 300, { label: 'Vathorst Zuid LEC', lecId: 7, buildingCount: 4 }),
]

/** Network glyphs: grid, transformer, bus bar, taps, junctions and building tiles. */
const NETWORK_NODES: Node[] = [
  at('gridSource', 'gridNode', 0, 0, { label: 'MV grid (10 kV)' }),
  at('transformer-7', 'transformerNode', 8, 110, { label: '630 kVA MV/LV' }, true),
  { ...at('lvBus-7', 'busBarNode', 120, 150, { carrier: 'electricity', arrowLeft: true, arrowRight: true }), style: { width: 420 } },
  { ...at('heatBus', 'busBarNode', 120, 210, { carrier: 'heat' }), style: { width: 420 } },
  at('tap-101', 'tapNode', 176, 250, { label: 'LV tap VZ-03/1' }),
  at('tap-102', 'tapNode', 382, 250, { label: 'LV tap VZ-03/2' }, true),
  at('j-elec', 'junctionNode', 620, 146, { carrier: 'electricity' }),
  at('j-heat', 'junctionNode', 620, 206, { carrier: 'heat' }),
  at('building-101', 'buildingNode', 144, 310, makeNodeData('buildingNode', { label: 'Rijwoningen A', buildingId: 101, assetBadges: ['PV', 'HP'], connectedToNetwork: true })),
  at('building-103', 'buildingNode', 350, 310, SUPERMARKET, true),
  at('building-104', 'buildingNode', 556, 310, makeNodeData('buildingNode', { label: 'De Horizon', buildingId: 104, assetBadges: ['Boiler'], connectedToNetwork: false, lecHighlightColor: 'var(--status-blue)' })),
]

const ZONE_NODES: Node[] = ZONE_DEFS.slice(0, 3).map((zone, index) => ({
  id: `zone-${zone.id}`,
  type: 'zoneBoundaryNode',
  position: { x: index * 300, y: 0 },
  data: { zoneName: zone.label, bgColor: zone.bgColor, borderColor: zone.borderColor, labelColor: zone.labelColor },
  style: { width: 260, height: 160 },
  selectable: false,
}))

function cableBuilding(id: number, label: string, x: number, badges: string[]): Node {
  return at(`building-${id}`, 'buildingNode', x, 0, makeNodeData('buildingNode', { label, buildingId: id, assetBadges: badges, connectedToNetwork: true }))
}

function cable(id: string, source: string, target: string, data: Record<string, unknown>, selected = false): Edge {
  return { id, type: 'energyEdge', source, sourceHandle: 'right', target, targetHandle: 'left', selected, data: { carrier: 'conductor', ...data } }
}

const CABLE_NODES: Node[] = [
  cableBuilding(101, 'Rijwoningen A', 0, ['PV', 'HP']),
  cableBuilding(102, 'De Laak', 240, ['PV', 'HP']),
  cableBuilding(103, 'Supermarkt', 480, ['PV', 'BESS', 'EV']),
  cableBuilding(104, 'De Horizon', 720, ['Boiler']),
]

const CABLE_EDGES: Edge[] = [
  cable('c-101-102', 'building-101', 'building-102', { distance_meters: 85, cable_type: 'overhead' }),
  cable('c-102-103', 'building-102', 'building-103', { distance_meters: 140, cable_type: 'underground' }),
  cable('c-103-104', 'building-103', 'building-104', { distance_meters: 1250, cable_type: 'submarine' }, true),
]

const GUIDE_NODES: Node[] = [
  at('pv', 'pvNode', 0, 0, makeNodeData('pvNode', { capacity_kw: 180 })),
  at('bess', 'bessNode', 0, 160, makeNodeData('bessNode', { capacity_kw: 100, storage_kwh: 215 })),
  at('heatPump', 'heatPumpNode', 300, 0, makeNodeData('heatPumpNode', { capacity_kw: 60, efficiency: 3.8 })),
]

const DIAGRAM_ASSETS: OneLineDiagramAsset[] = [
  { id: 506, name: 'Rooftop PV Supermarkt', asset_type: 'SOLAR_PV', capacity_kw: 150 },
  { id: 505, name: 'Community BESS', asset_type: 'BATTERY', capacity_kw: 100 },
  { id: 504, name: 'Collective heat pump', asset_type: 'HEAT_PUMP', capacity_kw: 80 },
  { id: 507, name: 'EV chargers', asset_type: 'EV_CHARGER', capacity_kw: 44 },
  { id: 508, name: 'Gas boiler', asset_type: 'BOILER', capacity_kw: 120 },
]

const TREE_BUILDINGS = [
  { id: 1, name: 'Residential block A', zone_index: 0, building_type: 'RESIDENTIAL', floor_area_m2: 2400, electricity_demand_kwh_m2_yr: 30, connected_to_network: true, lec_id: 1 },
  { id: 2, name: 'Residential block B', zone_index: 0, building_type: 'RESIDENTIAL', floor_area_m2: 1800, electricity_demand_kwh_m2_yr: 30, connected_to_network: true, lec_id: 1 },
  { id: 3, name: 'School De Regenboog', zone_index: 0, building_type: 'SCHOOL', floor_area_m2: 3200, electricity_demand_kwh_m2_yr: 45, connected_to_network: true, lec_id: 1 },
  { id: 4, name: 'Office Buiksloterham', zone_index: 1, building_type: 'OFFICE', floor_area_m2: 5200, electricity_demand_kwh_m2_yr: 70, connected_to_network: true, lec_id: 2 },
  { id: 5, name: 'Supermarket', zone_index: 1, building_type: 'RETAIL', floor_area_m2: 2100, electricity_demand_kwh_m2_yr: 220, connected_to_network: true, lec_id: 2 },
  { id: 6, name: 'Sports hall (not yet connected)', zone_index: 1, building_type: 'MIXED', connected_to_network: false, lec_id: null },
]

const treeAsset = (id: number, building_id: number, asset_type: string, capacity_kw: number, storage_kwh: number | null = null): Asset => ({
  id, name: asset_type, asset_type, capacity_kw, storage_kwh, efficiency: null, environment_id: 42, building_id,
})

const TREE_ASSETS: Asset[] = [
  treeAsset(1, 1, 'SOLAR_PV', 80),
  treeAsset(2, 3, 'SOLAR_PV', 120),
  treeAsset(3, 3, 'BATTERY', 50, 100),
  treeAsset(4, 5, 'SOLAR_PV', 150),
  treeAsset(5, 5, 'HEAT_PUMP', 40),
  treeAsset(6, 5, 'BATTERY', 100, 215),
]

const TREE_CABLES = [
  { id: 'cable-lv0-1', source: 'lvBus-0', sourceHandle: 'bottom-left', target: 'tap-1', targetHandle: 'top', distance_meters: 85, cable_type: 'underground' as const, max_capacity_kw: 250 },
  { id: 'cable-mv-tx1', source: 'mvBus', sourceHandle: 'bottom-center', target: 'transformer-1', targetHandle: 'top', distance_meters: 1250, cable_type: 'submarine' as const },
]

const TREE_LECS = [
  { id: 1, name: 'Amsterdam-Noord LEC' },
  { id: 2, name: 'Buiksloterham Coöperatie' },
]

const dockHandlers = {
  onHoverLec: fn(),
  onSelectLec: fn(),
  onApplyTemplate: fn(),
  onDeleteTemplate: fn(),
  onEditTemplate: fn(),
  onSaveTemplate: fn(),
  onCreateLec: fn(),
}

// ── Context menus (right-click targets) ─────────────────────────────────────

type MenuAnchor = { x: number; y: number; onClose: () => void }

function RightClickTarget({ label, menu }: { label: string; menu: (anchor: MenuAnchor) => ReactNode }) {
  const [anchor, setAnchor] = useState<{ x: number; y: number } | null>(null)
  const open = (event: MouseEvent) => {
    event.preventDefault()
    setAnchor({ x: event.clientX, y: event.clientY })
  }
  return (
    <div
      data-testid={`${label}-target`}
      onContextMenu={open}
      className="flex h-28 items-center justify-center rounded-lg border border-dashed border-(--border-default) bg-(--surface-canvas)"
    >
      <Text size="sm" tone="muted">Right-click: {label}</Text>
      {anchor && menu({ ...anchor, onClose: () => setAnchor(null) })}
    </div>
  )
}

function ContextMenusGrid() {
  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
      <RightClickTarget
        label="canvas"
        menu={(anchor) => (
          <CanvasContextMenu
            {...anchor}
            onAddBuilding={fn()}
            onOpenTemplates={fn()}
            onOrganizeGrid={fn()}
            onCreateLec={fn()}
            onZoomToFit={fn()}
          />
        )}
      />
      <RightClickTarget
        label="node"
        menu={(anchor) => (
          <NodeContextMenu
            {...anchor}
            label="Supermarkt Vathorst"
            showConnectNearby
            nearbyNodes={[
              { id: 'building-102', label: 'Appartementen De Laak', distance: '85m' },
              { id: 'building-104', label: 'Basisschool De Horizon', distance: '210m' },
            ]}
            onEdit={fn()}
            onToggle={fn()}
            onDelete={fn()}
            onConnectTo={fn()}
            onSaveAsTemplate={fn()}
          />
        )}
      />
      <RightClickTarget
        label="connection"
        menu={(anchor) => (
          <EdgeContextMenu
            {...anchor}
            edgeId="custom-101-102"
            distance={1250}
            cableType="underground"
            onDelete={fn()}
            onAddWaypoint={fn()}
            onSetCableType={fn()}
          />
        )}
      />
    </div>
  )
}

// ── Meta ────────────────────────────────────────────────────────────────────

const meta: Meta = {
  title: 'Features/Energy System',
  parameters: { layout: 'fullscreen' },
}

export default meta
type Story = StoryObj

/** Every energy-system component: canvas, editor chrome, nodes, edges, panels, dialogs' triggers and diagrams. */
export const Overview: Story = {
  render: () => (
    <div className="flex flex-col gap-10 p-8">
      <Section
        title="Canvas"
        description="The environment editor canvas: buildings on the LV network with communities, taps and a custom underground cable; the guided single-site planner below."
      >
        <State label="Network canvas · custom cable" className="h-[560px]">
          <EnergySystemFlow
            {...flowHandlers}
            buildings={BUILDINGS}
            assets={ASSETS}
            gridCanvasState={GRID_STATE_WITH_CABLE}
            selectedNodeId={null}
            lecs={GRID_LECS}
            activeLecId={null}
            hoveredLecId={null}
          />
        </State>
        <FlowCanvas
          nodes={buildNodes(SYSTEM_CONFIG, LIVE_SNAPSHOT, noop, noop, null, FLOW_LECS)}
          edges={buildGuidedEdges(SYSTEM_CONFIG, FLOW_LECS) as Edge[]}
          height={520}
        />
      </Section>

      <ToolbarSection />

      <Section
        title="Canvas toolbars"
        description="Floating pills over the canvas (the only surfaces with shadow-float): history + organise, bulk actions for a multi-selection, the component palette rail and the communities/templates dock."
      >
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <State label="History + organise" className="flex h-24 items-center justify-center">
            <FloatingCanvasToolbar canUndo canRedo onUndo={fn()} onRedo={fn()} onOrganizeGrid={fn()} />
          </State>
          <State label="Fresh canvas (nothing to undo)" className="flex h-24 items-center justify-center">
            <FloatingCanvasToolbar onUndo={fn()} onRedo={fn()} onOrganizeGrid={fn()} />
          </State>
        </div>
        <State label="Multi-selection" className="flex h-24 items-center justify-center">
          <MultiSelectToolbar count={3} onAction={fn()} />
        </State>
        <State label="Tools strip (diagram view, no panel open)" className="relative h-64">
          <EditorDock {...dockHandlers} lecs={LEC_ITEMS} activeLecId={null} hoveredLecId={null} templates={TEMPLATES} selectedCount={0} components />
        </State>
      </Section>

      <CanvasDocksSection />

      <Section
        title="Context menus"
        description="Right-click menus on the DS DropdownMenu grammar: canvas actions, node actions with nearby connections, and connection actions with the cable length."
      >
        <ContextMenusGrid />
      </Section>

      <Section
        title="Asset nodes"
        description="One NodeShell for every asset: icon tile, label, spec strip. Default, live result, selected (accent halo) and disabled (hatched, Inactive badge)."
      >
        <FlowCanvas nodes={ASSET_NODES} height={520} />
      </Section>

      <Section
        title="Network glyphs"
        description="Grid source, transformer, bus bars with taps and continuation arrows, junctions and building tiles (off-grid, selected, community highlight). Hover a building for its details card."
      >
        <FlowCanvas nodes={NETWORK_NODES} height={520} />
        <FlowCanvas nodes={ZONE_NODES} height={260} />
      </Section>

      <Section
        title="Connections"
        description="Cable styles: overhead (solid), underground (dashed), submarine (dotted, selected) with length labels; alignment guides while dragging."
      >
        <FlowCanvas nodes={CABLE_NODES} edges={CABLE_EDGES} height={300} />
        <FlowCanvas nodes={GUIDE_NODES} height={380}>
          <AlignmentGuides guides={[{ type: 'vertical', position: 0 }, { type: 'horizontal', position: 0 }]} />
        </FlowCanvas>
      </Section>

      <InspectorSection />
      <AssetCardsSection />
      <TemplateLibrarySection />
      <ScenariosSection />

      <Section
        title="One-line diagram"
        description="Grid → meter → AC bus → assets → load, with signed flows from an optimisation dispatch and a DS Legend of the asset types."
      >
        <div className="grid grid-cols-1 gap-4 2xl:grid-cols-2">
          <OneLineDiagram
            assets={DIAGRAM_ASSETS}
            loadKw={138}
            dispatchData={{ pv_kw: 126.4, battery_charge_kw: 42, battery_discharge_kw: 0, grid_import_kw: 0, grid_export_kw: 24.6, battery_soc: 68 }}
          />
          <OneLineDiagram assets={[]} loadKw={96} gridKw={96} />
        </div>
      </Section>

      <Section
        title="Network topology"
        description="Tree view of the grid: MV source → transformers → LV buses → buildings, filterable by voltage level and community."
      >
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          <State label="Transformer selected" className="h-[480px]">
            <NetworkTreeView buildings={TREE_BUILDINGS} lecs={TREE_LECS} assets={TREE_ASSETS} customEdges={TREE_CABLES} selectedNodeId="transformer-0" onNodeSelect={fn()} onNodeDoubleClick={fn()} />
          </State>
          <State label="No buildings" className="h-[480px]">
            <NetworkTreeView buildings={[]} lecs={[]} onNodeSelect={fn()} onNodeDoubleClick={fn()} />
          </State>
        </div>
      </Section>
    </div>
  ),
}

// ── Interactive states (one story per former `play`) ────────────────────────

function Frame({ children }: { children: ReactNode }) {
  return (
    <div className="p-8">
      <div className="relative h-[560px] overflow-hidden rounded-lg border border-(--border-default) bg-(--surface-canvas) [transform:translateZ(0)]">
        {children}
      </div>
    </div>
  )
}

/** Former DragPalette/Open: the components are a panel of the tools strip. */
export const PaletteOpen: Story = {
  render: () => (
    <Frame>
      <EditorDock {...dockHandlers} lecs={LEC_ITEMS} activeLecId={null} hoveredLecId={null} templates={TEMPLATES} selectedCount={0} components />
    </Frame>
  ),
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Components' }))
  },
}

/** Former EditorDock/CommunitiesOpen. */
export const DockCommunities: Story = {
  render: () => (
    <Frame>
      <EditorDock {...dockHandlers} lecs={LEC_ITEMS} activeLecId={7} hoveredLecId={null} templates={TEMPLATES} selectedCount={0} />
    </Frame>
  ),
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Communities' }))
  },
}

/** Former EditorDock/TemplatesOpen. */
export const DockTemplates: Story = {
  render: () => (
    <Frame>
      <EditorDock {...dockHandlers} lecs={LEC_ITEMS} activeLecId={null} hoveredLecId={null} templates={TEMPLATES} selectedCount={3} />
    </Frame>
  ),
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Templates' }))
  },
}

/** Former EditorDock/NoTemplates. */
export const DockNoTemplates: Story = {
  render: () => (
    <Frame>
      <EditorDock {...dockHandlers} lecs={LEC_ITEMS} activeLecId={null} hoveredLecId={null} templates={[]} selectedCount={0} />
    </Frame>
  ),
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Templates' }))
  },
}

/** Right-click a building: the node menu opens at the cursor with its actions. */
export const NodeMenu: Story = {
  render: () => (
    <div className="p-8">
      <ContextMenusGrid />
    </div>
  ),
  play: async ({ canvasElement }) => {
    fireEvent.contextMenu(within(canvasElement).getByTestId('node-target'), { clientX: 320, clientY: 120 })
    await expect(await screen.findByRole('menuitem', { name: /Edit properties/ })).toBeVisible()
    await expect(screen.getByRole('menuitem', { name: /Appartementen De Laak/ })).toBeVisible()
  },
}

/** Former NetworkTreeView play (fit view), applied to the populated tree. */
export const TopologyFitView: Story = {
  render: () => (
    <div className="p-8">
      <div className="h-[560px] overflow-hidden rounded-lg border border-(--border-default)">
        <NetworkTreeView buildings={TREE_BUILDINGS} lecs={TREE_LECS} assets={TREE_ASSETS} customEdges={TREE_CABLES} onNodeSelect={fn()} onNodeDoubleClick={fn()} />
      </div>
    </div>
  ),
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: /fit view/i }))
  },
}

// Panels, dialogs and template library (owned by the panels sections module).
export const CreateLecBuildingsSelected: Story = panelStories.CreateLecBuildingsSelected
export const CreateLecValidationError: Story = panelStories.CreateLecValidationError
export const CreateLecSubmitting: Story = panelStories.CreateLecSubmitting
export const CreateLecServerError: Story = panelStories.CreateLecServerError
export const SaveTemplateNamed: Story = panelStories.SaveTemplateNamed
export const EditTemplate: Story = panelStories.EditTemplate
export const RenameEnvironmentSaving: Story = panelStories.RenameEnvironmentSaving
export const TemplateLibraryLayouts: Story = panelStories.TemplateLibraryLayouts
