'use client'

import { BaseEdge, getSmoothStepPath, useInternalNode, type EdgeProps, type InternalNode } from '@xyflow/react'
import { memo } from 'react'
import {
  alignFeederToBus,
  getEnergyEdgeLabelPoint,
  getEnergyEdgeVisualPolicy,
  type BusBarSpan,
  type EnergyCarrier,
} from './connection-layer'
import { Text } from '@/components/ui'
import { formatDistance } from '@/lib/spatial-utils'
import { cn } from '@/lib/utils'

interface EnergyEdgeData extends Record<string, unknown> {
  carrier: EnergyCarrier
  label?: string
  distance_meters?: number
  waypoints?: Array<{ x: number; y: number }>
  cable_type?: 'overhead' | 'underground' | 'submarine'
  max_capacity_kw?: number
  onWaypointDrag?: (edgeId: string, waypointIndex: number, position: { x: number; y: number }) => void
}

/** Build an SVG path string through source → waypoints → target */
function buildWaypointPath(
  sx: number, sy: number,
  tx: number, ty: number,
  waypoints: Array<{ x: number; y: number }>,
): string {
  const points = [{ x: sx, y: sy }, ...waypoints, { x: tx, y: ty }]
  return points.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(' ')
}

function busBarSpan(node: InternalNode | undefined): BusBarSpan | null {
  const width = node?.measured.width
  if (node?.type !== 'busBarNode' || !width) return null
  const left = node.internals.positionAbsolute.x
  return { left, right: left + width }
}

export const EnergyEdge = memo(function EnergyEdge({
  id,
  source, target,
  sourceX, sourceY, targetX, targetY,
  sourcePosition, targetPosition,
  data,
  markerEnd,
  markerStart,
  animated,
  interactionWidth,
  selected,
}: EdgeProps) {
  const d = (data ?? { carrier: 'electricity' }) as EnergyEdgeData
  const sourceNode = useInternalNode(source)
  const targetNode = useInternalNode(target)
  const isConductor = d.carrier === 'conductor' || d.carrier === 'heat-conductor'
  const carrier = getEnergyEdgeVisualPolicy(d.carrier, Boolean(selected))

  // Cable type visual: overhead=solid, underground=dashed, submarine=dotted
  const dashArray =
    d.cable_type === 'underground' ? '6 4' :
    d.cable_type === 'submarine' ? '2 6' :
    undefined

  // Build path: use waypoints if present, otherwise standard paths
  let edgePath: string
  let labelX: number
  let labelY: number

  if (d.waypoints && d.waypoints.length > 0) {
    edgePath = buildWaypointPath(sourceX, sourceY, targetX, targetY, d.waypoints)
    const labelPoint = getEnergyEdgeLabelPoint({
      source: { x: sourceX, y: sourceY },
      target: { x: targetX, y: targetY },
      waypoints: d.waypoints,
    })
    labelX = labelPoint.x
    labelY = labelPoint.y
  } else if (isConductor) {
    const feeder = alignFeederToBus({
      sourceX, targetX, sourcePosition, targetPosition,
      sourceBar: busBarSpan(sourceNode),
      targetBar: busBarSpan(targetNode),
    })
    ;[edgePath, labelX, labelY] = getSmoothStepPath({
      sourceX: feeder.sourceX, sourceY, targetX: feeder.targetX, targetY,
      sourcePosition, targetPosition,
      borderRadius: 0,
    })
  } else {
    ;[edgePath, labelX, labelY] = getSmoothStepPath({
      sourceX, sourceY, targetX, targetY,
      sourcePosition, targetPosition,
      borderRadius: 16,
      offset: 24,
    })
  }

  return (
    <>
      {/* Glow track */}
      {!isConductor && (
        <path
          d={edgePath}
          fill="none"
          stroke={carrier.glow}
          strokeWidth={selected ? carrier.width + 8 : carrier.width + 4}
          style={{ filter: 'blur(5px)' }}
        />
      )}
      {isConductor && selected && (
        <path
          d={edgePath}
          fill="none"
          stroke={carrier.glow}
          strokeWidth={carrier.width + 10}
          style={{ filter: 'blur(6px)' }}
        />
      )}
      {/* Main edge */}
      <BaseEdge
        id={id}
        path={edgePath}
        markerEnd={markerEnd}
        markerStart={markerStart}
        interactionWidth={interactionWidth}
        style={{
          stroke: carrier.stroke,
          strokeWidth: carrier.width,
          strokeLinecap: 'round',
          strokeLinejoin: 'round',
          strokeDasharray: dashArray,
          opacity: isConductor && !selected ? 0.9 : 1,
        }}
        className={animated && !isConductor ? 'react-flow__edge-path--animated' : ''}
      />
      {/* Distance label — always visible on custom edges */}
      {(d.label || d.distance_meters) && (
        <foreignObject
          x={labelX - 32}
          y={labelY - 10}
          width={64}
          height={20}
          className="overflow-visible pointer-events-none"
        >
          <Text
            as="div"
            size="sm"
            weight="semibold"
            mono
            align="center"
            className={cn('whitespace-nowrap rounded-full px-1.5 py-0.5', carrier.labelClass)}
          >
            {d.label || (d.distance_meters ? formatDistance(d.distance_meters) : '')}
          </Text>
        </foreignObject>
      )}
      {/* Draggable waypoint handles */}
      {selected && d.waypoints && d.waypoints.map((wp, idx) => (
        <circle
          key={`wp-${idx}`}
          cx={wp.x}
          cy={wp.y}
          r={5}
          fill="var(--surface-bg)"
          stroke="var(--interactive-primary-bg)"
          strokeWidth={1.5}
          className="cursor-grab active:cursor-grabbing"
          style={{ pointerEvents: 'all' }}
          onMouseDown={(e) => {
            e.stopPropagation()
            if (d.onWaypointDrag) {
              d.onWaypointDrag(id, idx, { x: wp.x, y: wp.y })
            }
          }}
        />
      ))}
    </>
  )
})
