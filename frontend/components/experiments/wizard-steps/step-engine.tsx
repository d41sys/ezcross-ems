'use client'

import { Cpu } from '@/components/ui/solar-icons'
import { Badge, Card, Text } from '@/components/ui'
import type { Engine } from '@/lib/api/experiments'

interface StepEngineProps {
  engines: Engine[]
  value: string | null
  onChange: (id: string) => void
}

export function StepEngine({ engines, value, onChange }: StepEngineProps) {
  return (
    <div className="flex flex-col gap-3">
      <div className="px-1">
        <Text weight="semibold" className="text-(--text-default)">
          Engine
        </Text>
        <Text size="sm" tone="soft" className="mt-0.5">
          Choose the ML engine that will execute the experiment.
        </Text>
      </div>
      <div className="flex flex-col gap-2">
        {engines.map((engine) => (
          <Card
            key={engine.id}
            selectable
            selected={value === engine.id}
            onClick={() => onChange(engine.id)}
            className="p-4"
          >
            <div className="flex items-start gap-3">
              <Cpu className="size-5 shrink-0 mt-0.5 text-(--text-muted)" aria-hidden="true" />
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <Text weight="medium" size="sm" className="text-(--text-default)">
                    {engine.name}
                  </Text>
                  {engine.licenseStatus && (
                    <Badge variant={engine.licenseStatus === 'licensed' ? 'success' : 'warning'} size="sm">
                      {engine.licenseStatus === 'licensed' ? 'Gurobi: licensed' : 'Gurobi: size-limited (no license)'}
                    </Badge>
                  )}
                </div>
                {engine.description && (
                  <Text size="sm" tone="soft" className="mt-0.5">
                    {engine.description}
                  </Text>
                )}
              </div>
            </div>
          </Card>
        ))}
      </div>
    </div>
  )
}
