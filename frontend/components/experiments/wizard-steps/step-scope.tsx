'use client'

import { useEffect, useState } from 'react'
import { Building2, Globe, Network } from '@/components/ui/solar-icons'
import { Card, EmptyState, Spinner, Text } from '@/components/ui'
import type { OptimizationScope } from '@/lib/api/experiments'
import { getLecs, type LEC } from '@/lib/api/environments'

interface StepScopeProps {
  value: OptimizationScope | null
  onChange: (scope: OptimizationScope) => void
  lecId: number | null
  onLecChange: (lecId: number | null) => void
  environmentId: number | null
  token: string | null
}

const SCOPES: { id: OptimizationScope; label: string; description: string; icon: typeof Building2 }[] = [
  {
    id: 'building',
    label: 'Building',
    description: 'Optimise a single building\'s energy dispatch — battery, PV, EV charging',
    icon: Building2,
  },
  {
    id: 'lec',
    label: 'Local energy community',
    description: 'Optimise shared energy flows and peer-to-peer trading across a group of buildings',
    icon: Network,
  },
  {
    id: 'all',
    label: 'Entire environment',
    description: 'Optimise all energy assets across every building and LEC in the environment',
    icon: Globe,
  },
]

export function StepScope({ value, onChange, lecId, onLecChange, environmentId, token }: StepScopeProps) {
  const [lecOptions, setLecOptions] = useState<LEC[]>([])
  const [isLecLoading, setIsLecLoading] = useState(false)
  const [lecsFailed, setLecsFailed] = useState(false)
  const requestKey = environmentId && token ? `${environmentId}:${token}` : ''
  const [prevRequestKey, setPrevRequestKey] = useState('')
  if (prevRequestKey !== requestKey) {
    setPrevRequestKey(requestKey)
    if (requestKey) {
      setIsLecLoading(true)
    } else {
      setLecOptions([])
      setIsLecLoading(false)
    }
  }

  useEffect(() => {
    if (!environmentId || !token) return
    let active = true
    getLecs(token, environmentId)
      .then((lecs) => {
        if (!active) return
        setLecOptions(lecs)
        setLecsFailed(false)
      })
      .catch(() => {
        if (!active) return
        setLecOptions([])
        setLecsFailed(true)
      })
      .finally(() => {
        if (active) setIsLecLoading(false)
      })
    return () => {
      active = false
    }
  }, [environmentId, token])

  return (
    <div className="flex flex-col gap-3">
      <div className="px-1">
        <Text weight="semibold" className="text-(--text-default)">
          Optimisation scope
        </Text>
        <Text size="sm" tone="soft" className="mt-0.5">
          Define how broadly the optimiser should look.
        </Text>
      </div>

      <div className="flex flex-col gap-2">
        {SCOPES.map((s) => {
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

      {value === 'lec' && (
        <div className="mt-2 flex flex-col gap-2">
          <Text weight="medium" size="sm" className="text-(--text-default)">
            Select local energy community
          </Text>
          {isLecLoading ? (
            <div className="p-4 flex items-center justify-center">
              <Spinner size="sm" label="Loading local energy communities..." />
            </div>
          ) : lecOptions.length === 0 ? (
            <EmptyState
              size="compact"
              icon={<Network />}
              title={
                lecsFailed
                  ? 'Local energy communities could not be loaded'
                  : 'No local energy communities found in this environment'
              }
            />
          ) : (
            <div className="flex flex-col gap-2">
              {lecOptions.map((lec) => (
                <Card
                  key={lec.id}
                  selectable
                  selected={lecId === lec.id}
                  onClick={() => onLecChange(lec.id)}
                  className="p-4"
                >
                  <div className="flex items-start gap-3">
                    <Network className="size-5 shrink-0 mt-0.5 text-(--text-muted)" aria-hidden="true" />
                    <div className="min-w-0 flex-1">
                      <Text weight="medium" size="sm" className="text-(--text-default)">
                        {lec.name}
                      </Text>
                      {lec.description && (
                        <Text size="sm" tone="soft" className="mt-0.5">
                          {lec.description}
                        </Text>
                      )}
                    </div>
                  </div>
                </Card>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
