'use client'

import { useMemo, useState, useCallback, useLayoutEffect, useRef } from 'react'
import { Button, Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from '@/components/ui'
import { cn } from '@/lib/utils'
import { Maximize, Minus, Plus } from 'lucide-react'
import { TopologyNodeCard } from './topology-node-card'
import {
  buildTopologyTree,
  layoutTopologyTree,
  filterTopologyTree,
  type TopologyNode,
} from '@/lib/network-topology'
import type { GridCanvasCustomEdge } from '@/lib/environment-metadata'

interface Building {
  id: number
  name: string
  zone_index?: number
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
  customEdges?: GridCanvasCustomEdge[]
  selectedNodeId?: string | null
  onNodeSelect?: (nodeId: string) => void
  onNodeDoubleClick?: (nodeId: string) => void
  className?: string
}

const NODE_WIDTH = 160
const NODE_HEIGHT = 60

export function NetworkTreeView({
  buildings,
  lecs = [],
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

  // Build and layout the tree
  const tree = useMemo(
    () => buildTopologyTree(buildings, lecs, customEdges),
    [buildings, lecs, customEdges],
  )

  const filteredTree = useMemo(() => {
    const filter: { lecId?: number | null; voltageLevel?: string } = {}
    if (filterLecId !== 'all') filter.lecId = Number(filterLecId)
    if (filterVoltage !== 'all') filter.voltageLevel = filterVoltage
    if (!filter.lecId && !filter.voltageLevel) return tree
    return filterTopologyTree(tree, filter)
  }, [tree, filterLecId, filterVoltage])

  const flatNodes = useMemo(
    () => layoutTopologyTree(filteredTree),
    [filteredTree],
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
    if (flatNodes.length === 0) return
    const minX = Math.min(...flatNodes.map(n => n.x)) - NODE_WIDTH / 2
    const maxX = Math.max(...flatNodes.map(n => n.x)) + NODE_WIDTH / 2
    const minY = Math.min(...flatNodes.map(n => n.y)) - NODE_HEIGHT / 2
    const maxY = Math.max(...flatNodes.map(n => n.y)) + NODE_HEIGHT / 2
    const container = containerRef.current
    if (!container) return
    const cw = container.clientWidth
    const ch = container.clientHeight
    const treeW = maxX - minX
    const treeH = maxY - minY
    // 160: room for the cards' own height and the view switch in the bottom corner
    const newZoom = Math.min(cw / (treeW + 80), ch / (treeH + 160), 1.5)
    setZoom(newZoom)
    setPan({
      x: (cw - treeW * newZoom) / 2 - minX * newZoom,
      y: (ch - treeH * newZoom) / 2 - minY * newZoom,
    })
  }, [flatNodes])

  // The tree is laid out from the origin, so without a first fit its top and left cards are cut off.
  // Keyed on the tree's shape, not on array identity: a caller passing fresh arrays each render must
  // not refit (that looped), and a data refresh must not throw away the user's pan and zoom.
  const shapeKey = flatNodes.map(n => `${n.node.id}:${n.x}:${n.y}`).join()
  // eslint-disable-next-line react-hooks/exhaustive-deps -- handleFitView changes with array identity; shapeKey is the real trigger
  useLayoutEffect(() => handleFitView(), [shapeKey])

  // Node position lookup for edge drawing
  const nodePositions = useMemo(() => {
    const map = new Map<string, { x: number; y: number }>()
    for (const fn of flatNodes) {
      map.set(fn.node.id, { x: fn.x, y: fn.y })
    }
    return map
  }, [flatNodes])

  return (
    <div className={cn('relative h-full overflow-hidden', className)}>
      {/* Canvas */}
      <div
        ref={containerRef}
        className="absolute inset-0 overflow-hidden"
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
          {/* Edge lines */}
          <svg aria-hidden="true" className="absolute inset-0 w-full h-full pointer-events-none" style={{ overflow: 'visible' }}>
            {flatNodes.map(fn => {
              if (!fn.parentId) return null
              const parentPos = nodePositions.get(fn.parentId)
              if (!parentPos) return null
              const isHighlighted = highlightedIds.has(fn.node.id) && highlightedIds.has(fn.parentId)
              return (
                <line
                  key={`edge-${fn.parentId}-${fn.node.id}`}
                  x1={parentPos.x}
                  y1={parentPos.y + NODE_HEIGHT / 2}
                  x2={fn.x}
                  y2={fn.y - NODE_HEIGHT / 2 + 8}
                  stroke={isHighlighted ? 'var(--interactive-primary-bg)' : 'var(--text-muted)'}
                  strokeWidth={isHighlighted ? 2 : 1}
                  strokeDasharray={isHighlighted ? undefined : '4 4'}
                />
              )
            })}
          </svg>

          {/* Node cards */}
          {flatNodes.map(fn => (
            <div
              key={fn.node.id}
              className="absolute"
              style={{
                left: fn.x - NODE_WIDTH / 2,
                top: fn.y - NODE_HEIGHT / 2,
                width: NODE_WIDTH,
              }}
            >
              <TopologyNodeCard
                id={fn.node.id}
                type={fn.node.type}
                label={fn.node.label}
                capacity_kw={fn.node.metadata.capacity_kw}
                utilization_pct={fn.node.metadata.utilization_pct}
                voltage_level={fn.node.metadata.voltage_level}
                selected={selectedNodeId === fn.node.id}
                highlighted={highlightedIds.has(fn.node.id)}
                onClick={() => onNodeSelect?.(fn.node.id)}
                onDoubleClick={() => onNodeDoubleClick?.(fn.node.id)}
                onMouseEnter={() => setHoveredNodeId(fn.node.id)}
                onMouseLeave={() => setHoveredNodeId(null)}
              />
            </div>
          ))}
        </div>
      </div>

      {/* Filters float where the other views keep the Installed card, under the action row and right of the left panel. */}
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
      <div role="group" aria-label="View controls" className="absolute bottom-2.5 right-2.5 z-10 flex flex-col overflow-hidden rounded-[var(--radius-md)] border border-[var(--border-default)] bg-[var(--surface-bg)]">
        <Button variant="ghost" size="icon" className="rounded-none" onClick={() => setZoom(z => Math.min(3, z * 1.2))} aria-label="Zoom in">
          <Plus className="size-4" />
        </Button>
        <Button variant="ghost" size="icon" className="rounded-none border-t border-[var(--border-subtle)]" onClick={() => setZoom(z => Math.max(0.3, z * 0.8))} aria-label="Zoom out">
          <Minus className="size-4" />
        </Button>
        <Button variant="ghost" size="icon" className="rounded-none border-t border-[var(--border-subtle)]" onClick={handleFitView} aria-label="Fit view">
          <Maximize className="size-4" />
        </Button>
      </div>
    </div>
  )
}
