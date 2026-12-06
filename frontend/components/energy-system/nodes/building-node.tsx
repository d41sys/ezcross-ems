'use client'

import { memo } from 'react'
import { Handle, Position, useStore, type NodeProps } from '@xyflow/react'
import { BuildingEnvIcon, Text } from '@/components/ui'
import { BUILDING_TYPES } from '@/lib/constants'
import { cn } from '@/lib/utils'
import type { EnergyNodeData } from '../types'
import { NodeResultBadge } from './node-result-badge'

/** Asset chip tints: node colour tokens mixed onto the white building tile. */
export const CHIP_COLORS: Record<string, { background: string; color: string }> = {
  PV:     { background: 'color-mix(in srgb, var(--node-pv) 22%, var(--surface-bg))', color: 'var(--warning-foreground)' },
  BESS:   { background: 'color-mix(in srgb, var(--node-bess) 18%, var(--surface-bg))', color: 'var(--info-foreground)' },
  HP:     { background: 'color-mix(in srgb, var(--node-heat-pump) 16%, var(--surface-bg))', color: 'var(--danger-foreground)' },
  Boiler: { background: 'color-mix(in srgb, var(--node-boiler) 18%, var(--surface-bg))', color: 'var(--danger-foreground)' },
  EV:     { background: 'color-mix(in srgb, var(--status-violet) 18%, var(--surface-bg))', color: 'var(--text-default)' },
}

function chipStyle(badge: string): { background: string; color: string } {
  return CHIP_COLORS[badge] ?? { background: 'var(--surface-subtle)', color: 'var(--text-muted)' }
}

export const BuildingNode = memo(function BuildingNode({ data, selected, dragging }: NodeProps) {
  const d = data as unknown as EnergyNodeData

  // React Flow scales the whole viewport via CSS transform on zoom, so anything
  // inside a node shrinks/grows with it. Counter-scale the hover panel by the
  // inverse zoom so it keeps a constant on-screen size at any zoom level.
  const zoom = useStore((s) => s.transform[2])
  const inverseZoom = zoom > 0 ? 1 / zoom : 1

  // LEC highlight color from node data
  const lecHighlightColor = d.lecHighlightColor as string | undefined

  // Selected is a green tint with no border; a community highlight is a coloured edge and halo.
  const borderColor = selected ? 'transparent' : lecHighlightColor ?? 'var(--border-default)'
  const halo = !selected && lecHighlightColor ? `0 0 0 3px color-mix(in srgb, ${lecHighlightColor} 25%, transparent)` : undefined

  return (
    <div className={cn('relative flex flex-col items-center', !dragging && 'group')} style={{ width: 80 }}>
      {/* Hover panel — hidden while dragging via group removal. Counter-scaled by
          inverse zoom so its on-screen size stays constant as the canvas zooms. */}
      <div
        className="pointer-events-none absolute z-50 w-48 opacity-0 transition-opacity duration-150 group-hover:opacity-100"
        style={{
          bottom: 'calc(100% + 6px)',
          left: '50%',
          transform: `translateX(-50%) scale(${inverseZoom})`,
          transformOrigin: 'bottom center',
        }}
        aria-hidden="true"
      >
        {/* Floating hover card: crisp hairline border, zero drop shadow. */}
        <div className="rounded-[12px] border border-(--border-default) bg-(--surface-bg) p-3 shadow-none">
          <Text size="sm" weight="semibold" truncate>{d.label}</Text>
          {d.buildingType && (
            <Text size="sm" tone="muted" className="mt-0.5">{BUILDING_TYPES.find((t) => t.value === d.buildingType)?.label ?? d.buildingType}</Text>
          )}
          <div className="my-2 border-t border-(--border-subtle)" />
          <div className="space-y-1">
            {d.elec_demand_kw != null && (
              <div className="flex justify-between">
                <Text size="sm" tone="muted">Elec demand</Text>
                <Text size="sm" weight="medium" className="tabular-nums">{d.elec_demand_kw.toFixed(1)} kW</Text>
              </div>
            )}
            {d.heat_demand_kw != null && d.heat_demand_kw > 0 && (
              <div className="flex justify-between">
                <Text size="sm" tone="muted">Heat demand</Text>
                <Text size="sm" weight="medium" className="tabular-nums">{d.heat_demand_kw.toFixed(1)} kW</Text>
              </div>
            )}
            {d.floorAreaM2 != null && (
              <div className="flex justify-between">
                <Text size="sm" tone="muted">Floor area</Text>
                <Text size="sm" weight="medium" className="tabular-nums">{d.floorAreaM2.toLocaleString()} m²</Text>
              </div>
            )}
            <div className="flex justify-between">
              <Text size="sm" tone="muted">Status</Text>
              <Text size="sm" weight="medium" className={d.connectedToNetwork ? 'text-(--success-foreground)' : 'text-(--warning-foreground)'}>
                {d.connectedToNetwork ? 'Connected' : 'Off-grid'}
              </Text>
            </div>
          </div>
          {d.assetRows && d.assetRows.length > 0 && (
            <>
              <div className="my-2 border-t border-(--border-subtle)" />
              <div className="space-y-1">
                {d.assetRows.map((row) => (
                  <div key={`${row.label}-${row.value}`} className="flex justify-between">
                    <Text size="sm" tone="muted">{row.label}</Text>
                    <Text size="sm" weight="medium" mono tone="soft">{row.value}</Text>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
      {/* Building node glyph: a white tile with a hairline, like the network view's cards */}
      <div
        style={{ borderColor, boxShadow: halo }}
        className={cn(
          'flex w-[76px] flex-col items-center gap-1 rounded-[12px] border pt-2 transition-[border-color,background-color,box-shadow] duration-150 group-hover:ring-1 group-hover:ring-(--border-strong)',
          selected ? 'bg-(--interactive-selected-bg)' : 'bg-(--surface-bg)',
          d.assetBadges && d.assetBadges.length > 0 ? 'pb-1.5' : 'pb-2',
        )}
        aria-label={`Building: ${d.label}`}
        aria-describedby={`building-tooltip-${d.buildingId}`}
      >
        <BuildingEnvIcon className={cn('size-7', selected ? 'text-(--accent-text)' : 'text-(--text-default)')} aria-hidden="true" />

        {/* Asset chips — inside the block */}
        {d.assetBadges && d.assetBadges.length > 0 && (
          <div className="flex w-full flex-col items-center gap-1 px-1.5">
            {d.assetBadges.map((badge) => (
              <Text
                as="div"
                key={badge}
                className="flex h-6 w-full items-center justify-center rounded-[6px] text-[13px] font-medium leading-none"
                style={chipStyle(badge)}
              >
                {badge}
              </Text>
            ))}
          </div>
        )}
      </div>
      {/* Label: wider than the tile and up to two lines, so a name is not cut off */}
      <Text as="span" size="sm" weight="medium" tone="soft" align="center" className="mt-1.5 line-clamp-2 w-28 leading-tight">
        {d.label}
      </Text>
      {d.resultOverlay && <NodeResultBadge overlay={d.resultOverlay} compact />}
      {/* Handles */}
      <Handle
        type="target"
        position={Position.Top}
        id="top"
        style={{ width: 6, height: 6, background: 'transparent', border: 'none', top: 0, left: '50%', transform: 'translateX(-50%)', opacity: 0 }}
      />
      <Handle
        type="source"
        position={Position.Bottom}
        id="bottom"
        style={{ width: 6, height: 6, background: 'transparent', border: 'none', bottom: 0, left: '50%', transform: 'translateX(-50%)', opacity: 0 }}
      />
      <Handle
        type="target"
        position={Position.Left}
        id="left"
        style={{ width: 6, height: 6, background: 'transparent', border: 'none', left: 0, top: '50%', transform: 'translateY(-50%)', opacity: 0 }}
      />
      <Handle
        type="source"
        position={Position.Right}
        id="right"
        style={{ width: 6, height: 6, background: 'transparent', border: 'none', right: 0, top: '50%', transform: 'translateY(-50%)', opacity: 0 }}
      />
    </div>
  );
})
