'use client'

import { Gauge } from '@/components/ui/solar-icons'
import { Card, Text } from '@/components/ui'
import type { KpiOption } from '@/lib/api/experiments'

interface StepKpisProps {
  kpis: KpiOption[]
  value: string[]
  onChange: (ids: string[]) => void
  experimentName?: string
}

export function StepKpis({ kpis, value, onChange }: StepKpisProps) {
  function toggle(id: string) {
    onChange(value.includes(id) ? value.filter((v) => v !== id) : [...value, id])
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="px-1">
        <Text weight="semibold" className="text-(--text-default)">
          Performance KPIs
        </Text>
        <Text size="sm" tone="soft" className="mt-0.5">
          Choose which metrics to compute and display in results.
        </Text>
      </div>
      <div className="flex flex-col gap-2">
        {kpis.map((kpi) => (
          <Card
            key={kpi.id}
            selectable
            selectionMode="multiple"
            selected={value.includes(kpi.id)}
            onClick={() => toggle(kpi.id)}
            className="p-4"
          >
            <div className="flex items-start gap-3">
              <Gauge className="size-5 shrink-0 mt-0.5 text-(--text-muted)" aria-hidden="true" />
              <Text weight="medium" size="sm" className="text-(--text-default)">
                {kpi.label}
              </Text>
            </div>
          </Card>
        ))}
      </div>
    </div>
  )
}
