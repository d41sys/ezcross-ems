'use client'

import { useEffect, useState } from 'react'
import type { LucideIcon } from '@/components/ui/solar-icons'
import { AlertTriangle, CheckCircle2, Clock, Plus, TrendingUp } from '@/components/ui/solar-icons'
import {
  Alert,
  Badge,
  Button,
  EmptyState,
  FieldLabel,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Link,
  Spinner,
  Text,
} from '@/components/ui'
import { cn } from '@/lib/utils'
import { getExperiment, getExperiments, type Experiment } from '@/lib/api/experiments'
import type { ForecastType } from '@/lib/api/forecast-tasks'
import { ForecastReviewPanel } from './ForecastReviewPanel'

interface ForecastSourceSelectorProps {
  role: ForecastType
  token: string
  selectedId?: number
  onSelect: (id?: number) => void
  requireQuantiles?: boolean
  label?: string
}

/** One compatibility line under the picker. */
function Notice({ icon: Icon, tone, children }: { icon: LucideIcon; tone: 'success' | 'warning' | 'danger'; children: React.ReactNode }) {
  return (
    <div className="flex items-start gap-1.5">
      <Icon aria-hidden className={cn('mt-0.5 size-3.5 shrink-0', NOTICE_ICON[tone])} />
      <Text size="xs" tone={tone} leading="relaxed">
        {children}
      </Text>
    </div>
  )
}

const NOTICE_ICON = {
  success: 'text-(--success-foreground)',
  warning: 'text-(--warning-foreground)',
  danger: 'text-(--danger-foreground)',
} as const

const ROLE_LABELS: Record<ForecastType, string> = {
  electric_demand: 'Electric demand forecast',
  pv_generation: 'PV generation forecast',
  market_price: 'Market price forecast',
  heat_demand: 'Heat demand forecast',
}

export function ForecastSourceSelector({
  role,
  token,
  selectedId,
  onSelect,
  requireQuantiles = false,
  label,
}: ForecastSourceSelectorProps) {
  const [experiments, setExperiments] = useState<Experiment[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  // Reference time for staleness checks; read once so render stays pure.
  const [now] = useState(() => Date.now())

  const candidatesKey = `${token}:${role}`
  const [prevCandidatesKey, setPrevCandidatesKey] = useState(candidatesKey)
  if (prevCandidatesKey !== candidatesKey) {
    setPrevCandidatesKey(candidatesKey)
    if (token) {
      setLoading(true)
      setError(null)
    }
  }

  useEffect(() => {
    if (!token) return
    let cancelled = false
    ;(async () => {
      try {
        const all = await getExperiments(token)
        if (cancelled) return
        // Filter completed forecasting experiments
        const filtered = all.filter((e) => {
          if (e.service !== 'forecasting') return false
          if (e.status !== 'completed') return false
          // Match role if set, or accept general forecasting experiments
          const expRole = e.forecastType || e.targetRole
          if (expRole) return expRole === role
          // Fallback name matching
          const n = e.name.toLowerCase()
          if (role === 'electric_demand') return n.includes('demand') || n.includes('load') || n.includes('power')
          if (role === 'pv_generation') return n.includes('pv') || n.includes('solar')
          if (role === 'market_price') return n.includes('price') || n.includes('tariff')
          if (role === 'heat_demand') return n.includes('heat') || n.includes('thermal')
          return true
        })
        setExperiments(filtered)
      } catch {
        if (!cancelled) setError('Failed to load completed forecast sources.')
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [token, role])

  // The list carries no results: only the run itself says whether it fits.
  const [selectedDetail, setSelectedDetail] = useState<Experiment | null>(null)
  const [detailFailedId, setDetailFailedId] = useState<number | null>(null)
  const [prevSelectedId, setPrevSelectedId] = useState(selectedId)
  if (prevSelectedId !== selectedId) {
    setPrevSelectedId(selectedId)
    if (!selectedId) setSelectedDetail(null)
  }

  useEffect(() => {
    if (!token || !selectedId) return
    let alive = true
    getExperiment(selectedId, token)
      .then((exp) => {
        if (!alive) return
        setSelectedDetail(exp)
        setDetailFailedId(null)
      })
      .catch(() => {
        if (alive) setDetailFailedId(selectedId)
      })
    return () => {
      alive = false
    }
  }, [selectedId, token])

  const selectedExp = selectedDetail?.id === selectedId ? selectedDetail : null
  const results = selectedExp?.results as Record<string, unknown> | null
  const validThrough = (results?.valid_through as string | undefined) ?? null
  const isStale = validThrough ? new Date(validThrough).getTime() <= now : false
  const horizonHours =
    (typeof results?.horizon_hours === 'number' ? results.horizon_hours : null) ??
    (selectedExp?.forecastHorizonDays ? selectedExp.forecastHorizonDays * 24 : 24)
  const isHorizonShort = horizonHours < 24
  const hasQuantiles = Boolean(results?.p10 && results?.p90) || Boolean(results?.quantiles)
  const isQuantilesMissing = requireQuantiles && !hasQuantiles

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <FieldLabel htmlFor={`forecast-source-${role}`}>{label || ROLE_LABELS[role]}</FieldLabel>
        <Link href="/forecasting/new" size="sm" className="whitespace-nowrap text-xs">
          <Plus aria-hidden className="size-3" />
          Create forecast
        </Link>
      </div>

      {loading ? (
        <div className="flex items-center gap-2 py-2">
          <Spinner size="xs" />
          <Text variant="caption">Searching completed {ROLE_LABELS[role]} runs...</Text>
        </div>
      ) : error ? (
        <Alert variant="danger" size="compact" description={error} />
      ) : experiments.length === 0 ? (
        <EmptyState
          variant="dashed"
          size="compact"
          icon={<TrendingUp className="size-4" />}
          title={`No completed ${ROLE_LABELS[role].toLowerCase()} runs found.`}
          action={
            <Button asChild size="sm" variant="outline">
              <Link href="/forecasting/new" animation="none">
                <TrendingUp aria-hidden className="size-3.5" />
                Configure in forecasting workbench
              </Link>
            </Button>
          }
        />
      ) : (
        <div className="flex flex-col gap-2">
          <Select
            value={selectedId ? String(selectedId) : ''}
            onValueChange={(val) => onSelect(val ? Number(val) : undefined)}
          >
            <SelectTrigger id={`forecast-source-${role}`}>
              <SelectValue placeholder={`Select ${ROLE_LABELS[role]} source...`} />
            </SelectTrigger>
            <SelectContent>
              {experiments.map((exp) => {
                const expResults = exp.results as Record<string, unknown> | null
                const vt = (expResults?.valid_through as string | undefined) ?? null
                const stale = vt ? new Date(vt).getTime() <= now : false
                const model = exp.algorithmIds?.[0] || 'auto'

                return (
                  <SelectItem key={exp.id} value={String(exp.id)}>
                    <div className="flex w-full items-center justify-between gap-3">
                      <Text as="span" weight="medium" truncate>
                        <Text as="span" mono>#{exp.id}</Text> · {exp.name}
                      </Text>
                      <div className="flex shrink-0 items-center gap-1.5">
                        <Text as="span" mono size="2xs" tone="muted">
                          ({model.toUpperCase()})
                        </Text>
                        <Badge variant={stale ? 'warning' : 'success'} size="xs">
                          {stale ? 'Stale' : 'Fresh'}
                        </Badge>
                      </div>
                    </div>
                  </SelectItem>
                )
              })}
            </SelectContent>
          </Select>

          {!selectedExp && selectedId != null && detailFailedId === selectedId && (
            <Notice icon={AlertTriangle} tone="danger">
              This run could not be loaded, so whether it fits is not known. Reload the page to try again.
            </Notice>
          )}
          {selectedExp && (
            <div className="flex flex-col gap-1.5">
              {isStale && (
                <Notice icon={Clock} tone="warning">
                  Forecast valid_through has passed. Source is marked stale.
                </Notice>
              )}
              {isHorizonShort && (
                <Notice icon={AlertTriangle} tone="danger">
                  Forecast horizon (<Text as="span" mono>{horizonHours}h</Text>) is shorter than optimisation window.
                </Notice>
              )}
              {isQuantilesMissing && (
                <Notice icon={AlertTriangle} tone="warning">
                  Robust optimisation requires quantile intervals (P10/P90), but this run has none.
                </Notice>
              )}
              {!isStale && !isHorizonShort && !isQuantilesMissing && (
                <Notice icon={CheckCircle2} tone="success">
                  Compatible forecast source selected for optimisation.
                </Notice>
              )}
            </div>
          )}
        </div>
      )}

      {selectedId && <ForecastReviewPanel token={token} band={true} />}
    </div>
  )
}
