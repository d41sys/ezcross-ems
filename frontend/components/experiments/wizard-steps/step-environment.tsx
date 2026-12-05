'use client'

import { Building2, ChevronDown, ChevronUp, Database } from '@/components/ui/solar-icons'
import { useEffect, useId, useMemo, useState } from 'react'
import {
  Alert,
  Button,
  Card,
  Collapse,
  EmptyState,
  Input,
  Link,
  Skeleton,
  Text,
} from '@/components/ui'
import {
  PANEL_GROUP_CLASS,
  PANEL_GROUP_INNER_CLASS,
} from '@/lib/panel-disclosure'
import type { MetaLearnDatasetSummary } from '@/lib/api/experiments'

export interface MetaLearnConfig {
  datasetName: string | null
  buildings: string[]
  /** Real building name -> canned dataset profile (e.g. Building_1). */
  profileMap: Record<string, string>
  randomSeed: number
  simulationStartTimeStep: number
  simulationEndTimeStep: number | null
  episodeTimeSteps: number
  secondsPerTimeStep: number
}

interface Env { id: number; name: string }
interface StepEnvironmentProps {
  environments: Env[]
  value: number | null
  metalearn: MetaLearnConfig
  /** Loaded once by the wizard and passed down — the step never refetches. */
  datasets: MetaLearnDatasetSummary[]
  datasetsLoading: boolean
  datasetsError: boolean
  onRetryDatasets: () => void
  onChange: (id: number) => void
  onMetalearnChange: (config: MetaLearnConfig) => void
  onAutoSelectDataset: (name: string) => void
}

/** Humanize a vendored dataset folder name: citylearn_challenge_2022_phase_1 → Citylearn Challenge 2022 Phase 1. */
function datasetTitle(name: string): string {
  return name
    .split('_')
    .map(part => (part.length > 0 ? part[0].toUpperCase() + part.slice(1) : part))
    .join(' ')
}

/** Numeric field using DS Input with label prop. */
function CompactNumberField({
  id,
  label,
  value,
  min,
  max,
  onCommit,
}: {
  id: string
  label: string
  value: number
  min?: number
  max?: number
  onCommit: (v: number) => void
}) {
  const [draft, setDraft] = useState(String(value))
  const [prevValue, setPrevValue] = useState(value)
  if (prevValue !== value) {
    setPrevValue(value)
    setDraft(String(value))
  }

  function commit() {
    const parsed = Number(draft)
    if (!Number.isFinite(parsed)) { setDraft(String(value)); return }
    let next = parsed
    if (min !== undefined) next = Math.max(min, next)
    if (max !== undefined) next = Math.min(max, next)
    if (next !== value) onCommit(next)
    setDraft(String(next))
  }

  return (
    <Input
      id={id}
      label={label}
      type="number"
      inputMode="numeric"
      value={draft}
      min={min}
      max={max}
      onChange={e => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={e => { if (e.key === 'Enter') commit() }}
      className="text-numeric"
    />
  )
}

function AdvancedSimulationSettings({
  value,
  onChange,
}: {
  value: MetaLearnConfig
  onChange: (config: MetaLearnConfig) => void
}) {
  const [expanded, setExpanded] = useState(false)
  const seedId = useId()
  const startId = useId()
  const endId = useId()
  const episodeId = useId()
  const secondsId = useId()

  const start = value.simulationStartTimeStep
  const end = value.simulationEndTimeStep ?? start
  const maxEpisodeTimeSteps = end - start + 1

  function handleStartChange(nextStart: number) {
    const nextEnd = Math.max(end, nextStart)
    onChange({
      ...value,
      simulationStartTimeStep: nextStart,
      simulationEndTimeStep: nextEnd,
      episodeTimeSteps: Math.min(value.episodeTimeSteps, nextEnd - nextStart + 1),
    })
  }

  function handleEndChange(nextEnd: number) {
    onChange({
      ...value,
      simulationEndTimeStep: nextEnd,
      episodeTimeSteps: Math.min(value.episodeTimeSteps, nextEnd - start + 1),
    })
  }

  return (
    <div className={PANEL_GROUP_CLASS}>
      <Button
        type="button"
        variant="ghost"
        onClick={() => setExpanded(prev => !prev)}
        aria-expanded={expanded}
        className="flex w-full items-center justify-between px-3 py-2.5 text-left"
      >
        <div>
          <Text size="sm" weight="semibold" className="text-(--text-default)">
            Advanced simulation settings
          </Text>
          {!expanded && (
            <Text size="sm" tone="soft" className="mt-0.5">
              Seed {value.randomSeed} · steps {start}–{end} · {value.secondsPerTimeStep}s/step
            </Text>
          )}
        </div>
        {expanded
          ? <ChevronUp className="size-4 shrink-0 text-(--text-soft)" />
          : <ChevronDown className="size-4 shrink-0 text-(--text-soft)" />}
      </Button>
      <Collapse open={expanded} lazy>
        <div className={PANEL_GROUP_INNER_CLASS}>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <CompactNumberField
              id={seedId}
              label="Random seed"
              value={value.randomSeed}
              min={0}
              onCommit={v => onChange({ ...value, randomSeed: v })}
            />
            <CompactNumberField
              id={startId}
              label="Sim start step"
              value={start}
              min={0}
              onCommit={handleStartChange}
            />
            <CompactNumberField
              id={endId}
              label="Sim end step"
              value={end}
              min={start}
              onCommit={handleEndChange}
            />
            <CompactNumberField
              id={episodeId}
              label="Episode steps"
              value={value.episodeTimeSteps}
              min={1}
              max={maxEpisodeTimeSteps}
              onCommit={v => onChange({ ...value, episodeTimeSteps: v })}
            />
          </div>
          <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <CompactNumberField
              id={secondsId}
              label="Seconds per step"
              value={value.secondsPerTimeStep}
              min={1}
              onCommit={v => onChange({ ...value, secondsPerTimeStep: v })}
            />
          </div>
        </div>
      </Collapse>
    </div>
  )
}

export function StepEnvironment({
  environments,
  value,
  metalearn,
  onChange,
  onMetalearnChange,
  onAutoSelectDataset,
  datasets,
  datasetsLoading,
  datasetsError,
  onRetryDatasets,
}: StepEnvironmentProps) {
  useEffect(() => {
    if (datasets.length === 1) onAutoSelectDataset(datasets[0].name)
  }, [datasets, onAutoSelectDataset])

  const selectedDataset = datasets.find(d => d.name === metalearn.datasetName) ?? null
  const [datasetQuery, setDatasetQuery] = useState('')
  const [showAllDatasets, setShowAllDatasets] = useState(false)
  const MAX_VISIBLE_DATASETS = 6

  const normalizedQuery = datasetQuery.trim().toLowerCase()
  const filteredDatasets = useMemo(() => {
    if (normalizedQuery === '') return datasets
    return datasets.filter(ds =>
      datasetTitle(ds.name).toLowerCase().includes(normalizedQuery)
      || ds.name.toLowerCase().includes(normalizedQuery),
    )
  }, [datasets, normalizedQuery])

  const visibleDatasets = useMemo(() => {
    if (showAllDatasets || normalizedQuery !== '') return filteredDatasets
    return filteredDatasets.slice(0, MAX_VISIBLE_DATASETS)
  }, [filteredDatasets, showAllDatasets, normalizedQuery])
  const hiddenCount = filteredDatasets.length - visibleDatasets.length

  return (
    <div className="flex flex-col gap-4">
      {/* Environment Section */}
      <div className="flex flex-col gap-2">
        <div className="px-1">
          <Text weight="semibold" className="text-(--text-default)">
            Environment
          </Text>
          <Text size="sm" tone="soft" className="mt-0.5">
            Select the environment to optimise.
          </Text>
        </div>
        <div className="flex flex-col gap-2">
          {environments.map((env) => (
            <Card
              key={env.id}
              selectable
              selected={value === env.id}
              onClick={() => onChange(env.id)}
              className="p-4"
            >
              <div className="flex items-start gap-3">
                <Building2 className="size-5 shrink-0 mt-0.5 text-(--text-muted)" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-2">
                    <Text weight="medium" size="sm" className="text-(--text-default)">
                      {env.name}
                    </Text>
                    <Link
                      href={`/environments/${env.id}?returnTo=${encodeURIComponent('/experiments?wizard=reopen')}`}
                      aria-label={`Open ${env.name} in editor`}
                      onClick={(e) => e.stopPropagation()}
                      size="sm"
                      animation="arrow"
                      className="whitespace-nowrap"
                    >
                      Open editor
                    </Link>
                  </div>
                </div>
              </div>
            </Card>
          ))}
        </div>
      </div>

      {/* Dataset / Challenge Section */}
      <div className="flex flex-col gap-2">
        <div className="px-1">
          <Text weight="semibold" className="text-(--text-default)">
            Dataset / Challenge
          </Text>
          <Text size="sm" tone="soft" className="mt-0.5">
            Pick the canned simulation dataset. Its building profiles are what the Building step maps onto.
          </Text>
        </div>

        {datasetsError ? (
          <div className="flex flex-col gap-2 py-2">
            <Alert variant="danger" description="Failed to load datasets. Check your connection and retry." />
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="self-start"
              onClick={onRetryDatasets}
            >
              Retry
            </Button>
          </div>
        ) : datasetsLoading ? (
          <div className="flex flex-col gap-2">
            <Skeleton className="h-14 w-full rounded-token-md" />
            <Skeleton className="h-14 w-full rounded-token-md" />
          </div>
        ) : datasets.length === 0 ? (
          <EmptyState
            size="compact"
            icon={<Database />}
            title="No simulation datasets available."
          />
        ) : (
          <div className="flex flex-col gap-2">
            {datasets.length > MAX_VISIBLE_DATASETS && (
              <Input
                type="search"
                aria-label="Search datasets"
                placeholder={`Search ${datasets.length} datasets…`}
                value={datasetQuery}
                onChange={(e) => setDatasetQuery(e.target.value)}
              />
            )}
            {visibleDatasets.map((ds) => {
              const dsSelected = ds.name === metalearn.datasetName
              return (
                <Card
                  key={ds.name}
                  selectable
                  selected={dsSelected}
                  onClick={() =>
                    onMetalearnChange({
                      ...metalearn,
                      datasetName: ds.name,
                      buildings: [],
                      profileMap: {},
                    })
                  }
                  className="p-4"
                >
                  <div className="flex items-start gap-3">
                    <Database className="size-5 shrink-0 mt-0.5 text-(--text-muted)" aria-hidden="true" />
                    <div className="min-w-0 flex-1">
                      <Text weight="medium" size="sm" className="text-(--text-default)">
                        {datasetTitle(ds.name)}
                      </Text>
                      <Text size="sm" tone="soft" className="mt-0.5">
                        {ds.buildingCount} building profile{ds.buildingCount !== 1 ? 's' : ''} available
                      </Text>
                      {dsSelected && (
                        <Text size="sm" tone="soft" className="mt-1">
                          Step 4 maps selected buildings onto these profiles in selection order.
                        </Text>
                      )}
                    </div>
                  </div>
                </Card>
              )
            })}
            {normalizedQuery === '' && filteredDatasets.length > MAX_VISIBLE_DATASETS && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="self-start"
                onClick={() => setShowAllDatasets((prev) => !prev)}
                aria-expanded={showAllDatasets}
              >
                {showAllDatasets
                  ? 'Show fewer'
                  : `Show all ${filteredDatasets.length} datasets (${hiddenCount} more)`}
              </Button>
            )}
            {normalizedQuery !== '' && visibleDatasets.length === 0 && (
              <Text size="sm" tone="soft" className="py-2">
                No datasets match “{datasetQuery.trim()}”.
              </Text>
            )}
          </div>
        )}
      </div>

      <AdvancedSimulationSettings value={metalearn} onChange={onMetalearnChange} />

      <Text size="sm" tone="soft">
        Real multi-building scenarios require a Gurobi license configured on the backend. Without one, only tiny scenarios (roughly 1 building, ~24 steps) solve under Gurobi&apos;s free size-limited mode.
      </Text>
      {selectedDataset && metalearn.buildings.length > 0 && (
        <Text size="sm" tone="soft">
          {metalearn.buildings.length} building{metalearn.buildings.length !== 1 ? 's' : ''} selected for {datasetTitle(selectedDataset.name)} — adjust on the Building step.
        </Text>
      )}
    </div>
  )
}
