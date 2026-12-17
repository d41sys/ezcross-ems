'use client'

import { memo } from 'react'
import { Handle, Position, type NodeProps } from '@xyflow/react'
import { BatteryCharging } from '@/components/ui/solar-icons'
import { Progress, Text } from '@/components/ui'
import { NodeShell } from './node-shell'
import type { EnergyNodeData } from '../types'

const ELEC_HANDLE_STYLE = {
  width: 10,
  height: 10,
  background: 'var(--node-elec-demand)',
  border: '2px solid var(--surface-bg)',
  borderRadius: '50%',
  opacity: 0,
} as const

export const BessNode = memo(function BessNode({ data, selected }: NodeProps) {
  const d = data as unknown as EnergyNodeData

  const soc = d.live_data_available ? Math.round(d.live_battery_soc_pct ?? 0) : null

  return (
    <div className="relative">
      <NodeShell
        selected={!!selected}
        enabled={d.enabled}
        accentColor="var(--node-bess)"
        glowColor="color-mix(in srgb, var(--node-bess) 25%, transparent)"
        iconBg="var(--node-bess)"
        icon={<BatteryCharging className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />}
        label="Battery (BESS)"
        spec={`${d.storage_kwh} kWh · ${d.capacity_kw} kW`}
        specColor="text-(--info-foreground)"
        showSpec={false}
        resultOverlay={d.resultOverlay}
      >
        {/* SoC mini bar */}
        <div className="rounded-[6px] bg-(--surface-subtle) px-2 py-1.5">
          {soc != null ? (
            <>
              <div className="mb-0.5 flex justify-between">
                <Text size="xs" tone="muted">State of charge</Text>
                <Text size="xs" weight="semibold" mono className="shrink-0 whitespace-nowrap text-(--info-foreground)">{soc}%</Text>
              </div>
              <Progress value={soc} size="sm" aria-label="Battery state of charge" />
            </>
          ) : (
            <Text size="xs" weight="medium" tone="muted">No result yet</Text>
          )}
        </div>
      </NodeShell>
      <Handle type="target" position={Position.Left} id="elec-in" style={{ ...ELEC_HANDLE_STYLE, left: -5 }} />
      <Handle type="source" position={Position.Right} id="elec-out" style={{ ...ELEC_HANDLE_STYLE, right: -5 }} />
    </div>
  )
})
