'use client'

import { LineChart, SlidersHorizontal } from '@/components/ui/solar-icons'
import { Card, Text } from '@/components/ui'
import type { ServiceType } from '@/lib/api/experiments'

interface StepServiceProps {
  value: ServiceType | null
  onChange: (service: ServiceType) => void
}

const SERVICES = [
  {
    id: 'forecasting' as const,
    label: 'Forecasting',
    description: 'Predict future energy demand or generation using time-series models',
    icon: LineChart,
  },
  {
    id: 'optimisation' as const,
    label: 'Optimisation',
    description: 'Minimise cost or maximise self-sufficiency with dispatch planning',
    icon: SlidersHorizontal,
  },
]

export function StepService({ value, onChange }: StepServiceProps) {
  return (
    <div className="flex flex-col gap-3">
      <div className="px-1">
        <Text weight="semibold" className="text-(--text-default)">
          Service type
        </Text>
        <Text size="sm" tone="soft" className="mt-0.5">
          Choose the experiment mode.
        </Text>
      </div>
      <div className="flex flex-col gap-2">
        {SERVICES.map((s) => {
          const Icon = s.icon
          return (
            <Card
              key={s.id}
              selectable
              selected={value === s.id}
              onClick={() => onChange(s.id)}
              className="p-4"
            >
              <div className="flex items-start gap-3">
                <Icon className="size-5 shrink-0 mt-0.5 text-(--text-muted)" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <Text weight="medium" size="sm" className="text-(--text-default)">
                    {s.label}
                  </Text>
                  <Text size="sm" tone="soft" className="mt-0.5">
                    {s.description}
                  </Text>
                </div>
              </div>
            </Card>
          )
        })}
      </div>
    </div>
  )
}
