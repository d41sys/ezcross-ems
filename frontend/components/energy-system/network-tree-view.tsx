'use client'

import { useMemo, useState, useCallback, useLayoutEffect, useRef } from 'react'
import {
  Button,
  FitCanvasIcon,
  MinusWorkbenchIcon,
  PlusWorkbenchIcon,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui'
import { cn } from '@/lib/utils'
import { TopologyBusBar, TopologyNodeCard } from './topology-node-card'
import { assetRow } from './asset-notation'
import { assignZoneIdx } from './flow-builders'
import { ZONE_DEFS } from './flow-constants'
import {
  DIAGRAM,
  buildTopologyEdgeLabels,
  buildTopologyTree,
  layoutPowerDiagram,
  layoutTopologyTree,
  filterTopologyTree,
  resolveFeederCables,
  type DiagramBox,
  type TopologyNode,
} from '@/lib/network-topology'
import type { GridCanvasCustomEdge } from '@/lib/environment-metadata'
import type { Asset } from '@/lib/api'
import { BUILDING_TYPES } from '@/lib/constants'
import { formatPower } from '@/lib/formatters'
import { formatDistance } from '@/lib/spatial-utils'

interface Building {
  id: number
  name: string
  zone_index?: number
  building_type?: string | null
  floor_area_m2?: number | null
  electricity_demand_kwh_m2_yr?: number | null
  connected_to_network: boolean
  lec_id?: number | null
}

interface Lec {
  id: number
  name: string
}

interface NetworkTreeViewProps {
  buildings: Building[]
  lecs?: Lec[]
  /** What is installed on the buildings; each shows its assets in the editor's notation. */
  assets?: Asset[]
  customEdges?: GridCanvasCustomEdge[]
  selectedNodeId?: string | null
  onNodeSelect?: (nodeId: string) => void
  onNodeDoubleClick?: (nodeId: string) => void
  className?: string
}

const HOURS_PER_YEAR = 8760
const ZONE_LABELS = ZONE_DEFS.map((zone) => zone.label)
// Feeders share one weight; the cable type changes the dash, as on the diagram.
const FEEDER_WIDTH = 1.5
const FEEDER_DASH = { underground: '6 4', submarine: '2 6' } as const
const DOT_GAP = 20
const ASSET_ROW_HEIGHT = 24

const trimWhole = (text: string) => text.replace('.0 ', ' ')

function countBuildings(node: TopologyNode): number {
  return node.type === 'building' ? 1 : node.children.reduce((sum, child) => sum + countBuildings(child), 0)
}

export function NetworkTreeView({
  buildings,
  lecs = [],
  assets = [],
  customEdges = [],
  selectedNodeId = null,
  onNodeSelect,
  onNodeDoubleClick,
  className,
}: NetworkTreeViewProps) {
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null)
  const [filterLecId, setFilterLecId] = useState<string>('all')
  const [filterVoltage, setFilterVoltage] = useState<string>('all')
  const containerRef = useRef<HTMLDivElement>(null)
  const isPanning = useRef(false)
  const lastMouse = useRef({ x: 0, y: 0 })

  // Build and layout the tree. A building sits in the zone the diagram puts it in, so both views agree.
  const tree = useMemo(
    () =>
      buildTopologyTree(
        buildings.map((building) => ({
          ...building,
          zone_index: building.zone_index ?? assignZoneIdx({ id: building.id, building_type: building.building_type }),
        })),
        lecs,
        customEdges,
        ZONE_LABELS,
      ),
    [buildings, lecs, customEdges],
  )

  const filteredTree = useMemo(() => {
    const filter: { lecId?: number | null; voltageLevel?: string } = {}
    if (filterLecId !== 'all') filter.lecId = Number(filterLecId)
    if (filterVoltage !== 'all') filter.voltageLevel = filterVoltage
    if (!filter.lecId && !filter.voltageLevel) return tree
    return filterTopologyTree(tree, filter)
  }, [tree, filterLecId, filterVoltage])

  const buildingsById = useMemo(() => new Map(buildings.map((building) => [building.id, building])), [buildings])

  const assetsByBuilding = useMemo(() => {
    const map = new Map<number, Array<{ label: string; value: string }>>()
    for (const asset of assets) {
      if (asset.building_id == null) continue
      map.set(asset.building_id, [...(map.get(asset.building_id) ?? []), assetRow(asset)])
    }
    return map
  }, [assets])

  const buildingAssets = useCallback(
    (node: TopologyNode) => (node.metadata.building_id != null ? assetsByBuilding.get(node.metadata.building_id) : undefined),
    [assetsByBuilding],
  )

  const layout = useMemo(
    () =>
      layoutPowerDiagram(layoutTopologyTree(filteredTree), (node) => {
        const rows = buildingAssets(node)?.length ?? 0
        return DIAGRAM.cardHeight + (rows > 0 ? rows * ASSET_ROW_HEIGHT + 2 : 0)
      }),
    [filteredTree, buildingAssets],
  )

  const cables = useMemo(
    () => resolveFeederCables(buildTopologyEdgeLabels(customEdges), layout.feeders),
    [customEdges, layout.feeders],
  )

  // Get highlighted subtree (all descendants of hovered node)
  const highlightedIds = useMemo(() => {
    if (!hoveredNodeId) return new Set<string>()
    const ids = new Set<string>()
    function collectIds(node: TopologyNode): void {
      ids.add(node.id)
      for (const child of node.children) collectIds(child)
    }
    function findAndCollect(node: TopologyNode): boolean {
      if (node.id === hoveredNodeId) {
        collectIds(node)
        return true
      }
      for (const child of node.children) {
        if (findAndCollect(child)) return true
      }
      return false
    }
    findAndCollect(filteredTree)
    return ids
  }, [hoveredNodeId, filteredTree])

  // Pan/zoom handlers
  const handleWheel = useCallback((e: React.WheelEvent) => {
    e.preventDefault()
    const delta = e.deltaY > 0 ? 0.9 : 1.1
    setZoom(z => Math.max(0.3, Math.min(3, z * delta)))
  }, [])

  const handleMouseDown = useCallback((e: React.MouseEvent) => {
    if (e.button === 1 || (e.button === 0 && e.shiftKey)) {
      isPanning.current = true
      lastMouse.current = { x: e.clientX, y: e.clientY }
    }
  }, [])

  const handleMouseMove = useCallback((e: React.MouseEvent) => {
    if (!isPanning.current) return
    const dx = e.clientX - lastMouse.current.x
    const dy = e.clientY - lastMouse.current.y
    lastMouse.current = { x: e.clientX, y: e.clientY }
    setPan(p => ({ x: p.x + dx, y: p.y + dy }))
  }, [])

  const handleMouseUp = useCallback(() => {
    isPanning.current = false
  }, [])

  const handleFitView = useCallback(() => {
    const container = containerRef.current
    if (!container || layout.boxes.length === 0) return
    const { left, top, right, bottom } = layout.bounds
    const cw = container.clientWidth
    const ch = container.clientHeight
    const treeW = right - left
    const treeH = bottom - top
    // 160: room for the view switch in the bottom corner and the filters on top
    const newZoom = Math.min(cw / (treeW + 80), ch / (treeH + 160), 1.5)
    setZoom(newZoom)
    setPan({
      x: (cw - treeW * newZoom) / 2 - left * newZoom,
      y: (ch - treeH * newZoom) / 2 - top * newZoom,
    })
  }, [layout])

  // The diagram is laid out from the origin, so without a first fit its top and left are cut off.
  // Keyed on the diagram's shape, not on array identity: a caller passing fresh arrays each render must
  // not refit (that looped), and a data refresh must not throw away the user's pan and zoom.
  const shapeKey = layout.boxes.map(box => `${box.node.id}:${box.left}:${box.top}:${box.width}:${box.height}`).join()
  // eslint-disable-next-line react-hooks/exhaustive-deps -- handleFitView changes with array identity; shapeKey is the real trigger
  useLayoutEffect(() => handleFitView(), [shapeKey])

  const renderBox = (box: DiagramBox) => {
    const { node } = box
    const handlers = {
      selected: selectedNodeId === node.id,
      highlighted: highlightedIds.has(node.id),
      onClick: () => onNodeSelect?.(node.id),
      onDoubleClick: () => onNodeDoubleClick?.(node.id),
      onMouseEnter: () => setHoveredNodeId(node.id),
      onMouseLeave: () => setHoveredNodeId(null),
    }
    if (box.kind === 'bar') {
      return <TopologyBusBar label={node.label} voltage_level={node.metadata.voltage_level} {...handlers} />
    }

    let detail: string | undefined
    if (node.type === 'transformer') {
      const count = countBuildings(node)
      detail = `${count} ${count === 1 ? 'building' : 'buildings'}`
    } else if (node.type === 'building') {
      const building = node.metadata.building_id != null ? buildingsById.get(node.metadata.building_id) : undefined
      const typeLabel = BUILDING_TYPES.find((type) => type.value === building?.building_type)?.label
      const averageKw = ((building?.electricity_demand_kwh_m2_yr ?? 0) * (building?.floor_area_m2 ?? 0)) / HOURS_PER_YEAR
      detail = [typeLabel, averageKw > 0 ? `${trimWhole(formatPower(averageKw))} avg` : undefined].filter(Boolean).join(' · ') || undefined
    }
    return (
      <TopologyNodeCard
        id={node.id}
        type={node.type}
        label={node.label}
        capacity_kw={node.metadata.capacity_kw}
        utilization_pct={node.metadata.utilization_pct}
        voltage_level={node.type === 'building' ? undefined : node.metadata.voltage_level}
        detail={detail}
        assets={buildingAssets(node)}
        {...handlers}
      />
    )
  }

  return (
    <div className={cn('relative h-full overflow-hidden', className)}>
      {/* Canvas: dotted like the diagram's, and the dots pan and zoom with it */}
      <div
        ref={containerRef}
        className="absolute inset-0 overflow-hidden"
        style={{
          backgroundImage: 'radial-gradient(circle, var(--border-strong) 1.5px, transparent 1.5px)',
          backgroundSize: `${DOT_GAP * zoom}px ${DOT_GAP * zoom}px`,
          backgroundPosition: `${pan.x}px ${pan.y}px`,
        }}
        onWheel={handleWheel}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onMouseLeave={handleMouseUp}
      >
        <div
          className="absolute inset-0 origin-top-left"
          style={{
            transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
          }}
        >
          {/* Feeders: orthogonal runs, one weight; a dot marks where a feeder joins a bus bar */}
          <svg aria-hidden="true" className="pointer-events-none absolute inset-0 h-full w-full" style={{ overflow: 'visible' }}>
            {layout.feeders.map(feeder => {
              const isHighlighted = highlightedIds.has(feeder.childId) && highlightedIds.has(feeder.parentId)
              const color = isHighlighted ? 'var(--interactive-primary-bg)' : 'var(--text-muted)'
              const cableType = cables.get(feeder.id)?.cable_type
              return (
                <g key={feeder.id}>
                  <path
                    d={feeder.points.map((point, index) => `${index === 0 ? 'M' : 'L'} ${point.x} ${point.y}`).join(' ')}
                    fill="none"
                    stroke={color}
                    strokeWidth={FEEDER_WIDTH}
                    strokeDasharray={cableType && cableType !== 'overhead' ? FEEDER_DASH[cableType] : undefined}
                  />
                  {feeder.taps.map(tap => (
                    <circle key={`${tap.x}:${tap.y}`} cx={tap.x} cy={tap.y} r={3} fill={color} />
                  ))}
                </g>
              )
            })}
          </svg>

          {/* Cable labels, where the user has drawn the connection with a length or a rating */}
          {layout.feeders.map(feeder => {
            const cable = cables.get(feeder.id)
            if (!cable) return null
            const text = [
              cable.label ?? (cable.cable_length_m ? formatDistance(cable.cable_length_m) : undefined),
              cable.capacity_kw != null ? `${cable.capacity_kw} kW` : undefined,
            ].filter(Boolean).join(' · ')
            if (!text) return null
            return (
              <span
                key={`cable-${feeder.id}`}
                title={cable.cable_type ? `${cable.cable_type[0].toUpperCase()}${cable.cable_type.slice(1)} cable` : undefined}
                className="pointer-events-none absolute -translate-x-1/2 -translate-y-1/2 whitespace-nowrap rounded-md border border-(--border-subtle) bg-(--surface-bg) px-1.5 py-0.5 font-mono text-xs text-(--text-soft)"
                style={{ left: feeder.labelAt.x, top: feeder.labelAt.y }}
              >
                {text}
              </span>
            )
          })}

          {/* Equipment cards and bus bars */}
          {layout.boxes.map(box => (
            <div
              key={box.node.id}
              className="absolute"
              style={{ left: box.left, top: box.top, width: box.width, height: box.height }}
            >
              {renderBox(box)}
            </div>
          ))}
        </div>
      </div>

      {/* Filters stay under the action row and beside the environment navigation. */}
      <div className="absolute top-14 left-[calc(var(--side-w,0px)+0.625rem)] z-10 flex gap-2">
        <Select value={filterVoltage} onValueChange={setFilterVoltage}>
          <SelectTrigger aria-label="Filter by voltage" className="w-[120px]">
            <SelectValue placeholder="Voltage" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All levels</SelectItem>
            <SelectItem value="110/10 kV">HV/MV</SelectItem>
            <SelectItem value="10 kV">MV</SelectItem>
            <SelectItem value="0.4 kV">LV</SelectItem>
          </SelectContent>
        </Select>
        {lecs.length > 0 && (
          <Select value={filterLecId} onValueChange={setFilterLecId}>
            <SelectTrigger aria-label="Filter by community" className="w-[140px]">
              <SelectValue placeholder="Community" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All LECs</SelectItem>
              {lecs.map(l => (
                <SelectItem key={l.id} value={String(l.id)}>{l.name}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
      </div>

      {/* Same zoom stack and corner as the map view. */}
      <div role="group" aria-label="View controls" className="absolute right-[calc(var(--agent-w,0px)+0.625rem)] bottom-2.5 z-10 flex flex-col overflow-hidden rounded-sm border border-(--border-default) bg-(--surface-bg)">
        <Button variant="ghost" size="icon" shape="square" className="rounded-none [&_svg]:size-3.5" onClick={() => setZoom(z => Math.min(3, z * 1.2))} aria-label="Zoom in">
          <PlusWorkbenchIcon aria-hidden="true" />
        </Button>
        <Button variant="ghost" size="icon" shape="square" className="rounded-none border-t border-(--border-subtle) [&_svg]:size-3.5" onClick={() => setZoom(z => Math.max(0.3, z * 0.8))} aria-label="Zoom out">
          <MinusWorkbenchIcon aria-hidden="true" />
        </Button>
        <Button variant="ghost" size="icon" shape="square" className="rounded-none border-t border-(--border-subtle) [&_svg]:size-3.5" onClick={handleFitView} aria-label="Fit view">
          <FitCanvasIcon aria-hidden="true" />
        </Button>
      </div>
    </div>
  )
}
