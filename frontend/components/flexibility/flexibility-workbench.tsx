'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import {
  Activity,
  ArrowDown,
  ArrowUp,
  BatteryCharging,
  CheckCircle2,
  Euro,
  Gauge,
  Layers,
  RefreshCw,
  ShieldCheck,
} from '@/components/ui/solar-icons'

import { DashboardPageShell } from '@/components/layout'
import {
  Alert,
  AlertDescription,
  AlertTitle,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  Field,
  FieldLabel,
  Input,
  Link,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
  type PageHeaderStat,
} from '@/components/ui'
import {
  ApiError,
  generateMarketOffers,
  getEnvironments,
  type Environment,
  type FlexibilityCountry,
  type MarketOffersResponse,
} from '@/lib/api'
import { FlexibilityEnvelopeChart } from './flexibility-envelope-chart'
import { FlexibilityLoading } from './flexibility-loading'

type HorizonPresetKey = '24h_15m' | '24h_1h'

interface HorizonPreset {
  label: string
  horizonSteps: number
  dtHours: number
}

const HORIZON_PRESETS: Record<HorizonPresetKey, HorizonPreset> = {
  '24h_15m': { label: '24h × 15-min MTU (96 steps)', horizonSteps: 96, dtHours: 0.25 },
  '24h_1h': { label: '24h × 1-hour (24 steps)', horizonSteps: 24, dtHours: 1.0 },
}

const CONFIDENCE_OPTIONS: { value: string; label: string }[] = [
  { value: '0.80', label: '80% (Balanced)' },
  { value: '0.90', label: '90% (Conservative)' },
  { value: '0.95', label: '95% (High certainty)' },
  { value: '0.99', label: '99% (Strict bankable)' },
]

const ASSET_TYPE_LABELS: Record<string, string> = {
  BATTERY: 'Battery (BESS)',
  SOLAR_PV: 'Solar PV',
  EV_CHARGER: 'EV Charger',
  HEAT_PUMP: 'Heat Pump',
  CHP: 'CHP',
  BOILER: 'Electric Boiler',
  SOLAR_THERMAL: 'Solar Thermal',
}

function formatKw(value: number): string {
  return value.toLocaleString('en-US', {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  })
}

function formatEur(value: number): string {
  return value.toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
}

export function FlexibilityWorkbench() {
  const { data: session, status } = useSession()
  const token = session?.user?.accessToken

  const [environments, setEnvironments] = useState<Environment[]>([])
  const [envsLoadedToken, setEnvsLoadedToken] = useState<string | null>(null)
  const [envsError, setEnvsError] = useState<string | null>(null)

  const [selectedEnvId, setSelectedEnvId] = useState<string>('')
  const [horizonKey, setHorizonKey] = useState<HorizonPresetKey>('24h_15m')
  const [confidenceStr, setConfidenceStr] = useState<string>('0.90')
  const [countryOverride, setCountryOverride] = useState<'AUTO' | FlexibilityCountry>('AUTO')
  const [gridLimitInput, setGridLimitInput] = useState<string>('')

  const [result, setResult] = useState<MarketOffersResponse | null>(null)
  const [computing, setComputing] = useState(false)
  const [computeError, setComputeError] = useState<string | null>(null)

  const envsLoading = status === 'loading' || (Boolean(token) && envsLoadedToken !== token)

  // Load real user environments from the backend and compute initial environment offers
  useEffect(() => {
    if (!token) return
    let ignore = false

    getEnvironments(token)
      .then(async (list) => {
        if (ignore) return
        setEnvironments(list)
        setEnvsError(null)
        setEnvsLoadedToken(token)
        if (list.length > 0) {
          const initialId = list[0].id
          setSelectedEnvId((prev) => prev || String(initialId))
          setComputing(true)
          setComputeError(null)
          try {
            const preset = HORIZON_PRESETS['24h_15m']
            const initialOffers = await generateMarketOffers(token, {
              environment_id: initialId,
              horizon_steps: preset.horizonSteps,
              dt_hours: preset.dtHours,
              confidence_level: 0.9,
            })
            if (!ignore) setResult(initialOffers)
          } catch (err: unknown) {
            if (!ignore) {
              setComputeError(
                err instanceof ApiError || err instanceof Error
                  ? err.message
                  : 'Failed to compute Flexibility Region and market offers',
              )
            }
          } finally {
            if (!ignore) setComputing(false)
          }
        }
      })
      .catch((err: unknown) => {
        if (ignore) return
        setEnvsError(err instanceof Error ? err.message : 'Failed to load environments')
        setEnvsLoadedToken(token)
      })

    return () => {
      ignore = true
    }
  }, [token])

  const runComputation = useCallback(
    async (envIdStr: string) => {
      if (!token || !envIdStr) return
      const envId = Number(envIdStr)
      if (!Number.isInteger(envId) || envId <= 0) return

      const preset = HORIZON_PRESETS[horizonKey]
      const confidence = Number(confidenceStr)
      const parsedGrid = gridLimitInput.trim() === '' ? null : Number(gridLimitInput)
      if (parsedGrid !== null && (!Number.isFinite(parsedGrid) || parsedGrid < 0)) {
        setComputeError('Grid limit must be a non-negative number in kW.')
        return
      }

      setComputing(true)
      setComputeError(null)
      try {
        const data = await generateMarketOffers(token, {
          environment_id: envId,
          country: countryOverride === 'AUTO' ? null : countryOverride,
          horizon_steps: preset.horizonSteps,
          dt_hours: preset.dtHours,
          confidence_level: confidence,
          grid_limit_kw: parsedGrid,
        })
        setResult(data)
      } catch (err: unknown) {
        const message =
          err instanceof ApiError || err instanceof Error
            ? err.message
            : 'Failed to compute Flexibility Region and market offers'
        setComputeError(message)
      } finally {
        setComputing(false)
      }
    },
    [token, horizonKey, confidenceStr, countryOverride, gridLimitInput],
  )

  const selectedEnvironment = useMemo(
    () => environments.find((e) => String(e.id) === selectedEnvId) ?? null,
    [environments, selectedEnvId],
  )

  const headerStats: PageHeaderStat[] = useMemo(() => {
    const region = result?.flexibility_region
    const totalEnergy = region ? region.total_up_energy_kwh + region.total_down_energy_kwh : 0
    const totalProducts = result?.offers.length ?? 0
    const eligibleCount = result?.eligible_product_count ?? 0

    return [
      {
        label: 'Peak upward flex',
        value: region ? formatKw(region.peak_up_kw) : '—',
        unit: 'kW',
        sublabel: 'Injection / load shed',
        tone: region && region.peak_up_kw > 0 ? 'success' : undefined,
        icon: <ArrowUp aria-hidden="true" />,
        testId: 'flex-kpi-peak-up',
      },
      {
        label: 'Peak downward flex',
        value: region ? formatKw(region.peak_down_kw) : '—',
        unit: 'kW',
        sublabel: 'Charge / curtailment',
        tone: region && region.peak_down_kw > 0 ? 'brand' : undefined,
        icon: <ArrowDown aria-hidden="true" />,
        testId: 'flex-kpi-peak-down',
      },
      {
        label: 'Flex energy headroom',
        value: region ? formatKw(totalEnergy) : '—',
        unit: 'kWh',
        sublabel: region
          ? `${formatKw(region.total_up_energy_kwh)} up · ${formatKw(region.total_down_energy_kwh)} down`
          : 'Cumulative conservative band',
        icon: <BatteryCharging aria-hidden="true" />,
        testId: 'flex-kpi-energy',
      },
      {
        label: 'Eligible market products',
        value: result ? `${eligibleCount} / ${totalProducts}` : '—',
        sublabel: result ? `${result.country} TSO & wholesale rules` : 'NL / SE / BE',
        tone: eligibleCount > 0 ? 'success' : 'warning',
        icon: <ShieldCheck aria-hidden="true" />,
        testId: 'flex-kpi-eligible',
      },
      {
        label: 'Estimated stack value',
        value: result ? `€${formatEur(result.total_estimated_revenue_eur)}` : '—',
        sublabel: 'Non-overlapping horizon stack',
        tone: result && result.total_estimated_revenue_eur > 0 ? 'brand' : undefined,
        icon: <Euro aria-hidden="true" />,
        testId: 'flex-kpi-revenue',
      },
    ]
  }, [result])

  if (status === 'loading' || envsLoading) {
    return <FlexibilityLoading />
  }

  return (
    <DashboardPageShell>
      <PageHeader
        size="sm"
        title="Flexibility regions & market offers"
        description="Compute chance-constrained flexibility envelopes from site DER assets and map headroom into market offers."
        badge={
          result ? (
            <Badge variant="brand" size="sm">
              {result.country} · {Math.round(result.flexibility_region.confidence_level * 100)}% confidence
            </Badge>
          ) : undefined
        }
        stats={headerStats}
      />

      {envsError && (
        <Alert variant="danger">
          <AlertTitle>Unable to load environments</AlertTitle>
          <AlertDescription>{envsError}</AlertDescription>
        </Alert>
      )}

      {environments.length === 0 && !envsError ? (
        <Card rounded="xl" className="border-(--border-default)">
          <CardContent className="py-10">
            <EmptyState
              icon={<Layers aria-hidden="true" />}
              title="No environments available"
              description="Create an energy environment with flexible assets (battery storage, EV chargers, heat pumps, solar PV, or CHP) to compute its conservative Flexibility Region and market offers."
              action={
                <Button asChild>
                  <Link href="/environments">Open Environments</Link>
                </Button>
              }
            />
          </CardContent>
        </Card>
      ) : (
        <>
          {/* Configuration & Run Controls */}
          <Card as="section" rounded="xl" className="border-(--border-default) shadow-none">
            <CardHeader>
              <CardTitle>Computation parameters</CardTitle>
              <CardDescription>
                Select an environment, market time unit resolution, and chance-constrained confidence level to evaluate conservative flexibility headroom.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-5">
                <Field>
                  <FieldLabel htmlFor="flex-env-select">Environment</FieldLabel>
                  <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
                    <SelectTrigger id="flex-env-select">
                      <SelectValue placeholder="Choose environment" />
                    </SelectTrigger>
                    <SelectContent>
                      {environments.map((env) => (
                        <SelectItem key={env.id} value={String(env.id)}>
                          {env.name} ({env.country})
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                <Field>
                  <FieldLabel htmlFor="flex-horizon-select">Horizon &amp; MTU</FieldLabel>
                  <Select
                    value={horizonKey}
                    onValueChange={(value) => setHorizonKey(value as HorizonPresetKey)}
                  >
                    <SelectTrigger id="flex-horizon-select">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {(Object.keys(HORIZON_PRESETS) as HorizonPresetKey[]).map((key) => (
                        <SelectItem key={key} value={key}>
                          {HORIZON_PRESETS[key].label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                <Field>
                  <FieldLabel htmlFor="flex-confidence-select">Confidence level</FieldLabel>
                  <Select value={confidenceStr} onValueChange={setConfidenceStr}>
                    <SelectTrigger id="flex-confidence-select">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {CONFIDENCE_OPTIONS.map((opt) => (
                        <SelectItem key={opt.value} value={opt.value}>
                          {opt.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                <Field>
                  <FieldLabel htmlFor="flex-country-select">Market country</FieldLabel>
                  <Select
                    value={countryOverride}
                    onValueChange={(v) => setCountryOverride(v as 'AUTO' | FlexibilityCountry)}
                  >
                    <SelectTrigger id="flex-country-select">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="AUTO">
                        Environment ({selectedEnvironment?.country ?? 'NL'})
                      </SelectItem>
                      <SelectItem value="NL">NL — TenneT / EPEX / GOPACS</SelectItem>
                      <SelectItem value="SE">SE — SvK / Nord Pool</SelectItem>
                      <SelectItem value="BE">BE — Elia / EPEX Belgium</SelectItem>
                    </SelectContent>
                  </Select>
                </Field>

                <Field>
                  <FieldLabel htmlFor="flex-grid-limit">Grid limit (kW, optional)</FieldLabel>
                  <Input
                    id="flex-grid-limit"
                    type="number"
                    min={0}
                    step={10}
                    placeholder="No override"
                    value={gridLimitInput}
                    onChange={(e) => setGridLimitInput(e.target.value)}
                  />
                </Field>
              </div>

              <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-(--border-subtle) pt-4">
                <Text variant="caption" tone="soft" className="min-w-0 wrap-anywhere">
                  {result
                    ? `Evaluated ${result.flexibility_region.asset_count} assets across ${result.flexibility_region.building_count} buildings in ${result.environment_name}.`
                    : 'Real building and DER asset capacities are loaded directly from the selected environment.'}
                </Text>
                <Button
                  type="button"
                  onClick={() => void runComputation(selectedEnvId)}
                  disabled={computing || !selectedEnvId}
                >
                  {computing ? (
                    <>
                      <Spinner size="sm" aria-hidden="true" />
                      Computing…
                    </>
                  ) : (
                    <>
                      <RefreshCw className="size-4" aria-hidden="true" />
                      Compute Flexibility Region &amp; Offers
                    </>
                  )}
                </Button>
              </div>
            </CardContent>
          </Card>

          {computeError && (
            <Alert variant="danger">
              <AlertTitle>Flexibility computation failed</AlertTitle>
              <AlertDescription>{computeError}</AlertDescription>
            </Alert>
          )}

          {result && result.flexibility_region.asset_count === 0 && (
            <Alert variant="warning">
              <AlertTitle>No flexible assets configured in {result.environment_name}</AlertTitle>
              <AlertDescription>
                This environment currently has 0 configured DER assets, so the conservative Flexibility Region is 0.0 kW and all market products are ineligible. Add assets in the environment editor to unlock market offers.
              </AlertDescription>
            </Alert>
          )}

          {/* Shaded Conservative Flexibility Region Envelope Chart */}
          <FlexibilityEnvelopeChart
            region={result?.flexibility_region ?? null}
            loading={computing && !result}
            error={computeError}
            onRetry={() => void runComputation(selectedEnvId)}
          />

          {/* Market-Product Mapping & Flex Offers Table */}
          <Card as="section" rounded="xl" className="border-(--border-default) shadow-none">
            <CardHeader
              action={
                result ? (
                  <Badge variant={result.eligible_product_count > 0 ? 'success' : 'neutral'} size="sm">
                    {result.eligible_product_count} of {result.offers.length} eligible
                  </Badge>
                ) : undefined
              }
            >
              <CardTitle>Market-Product Mapping &amp; Flex Offers</CardTitle>
              <CardDescription>
                Technical pre-qualification against {result?.country ?? 'European'} 15-min MTU market rules (minimum bid MW, symmetry, activation response time, and sustained endurance).
              </CardDescription>
            </CardHeader>
            <CardContent>
              {result ? (
                <Table framed scrollable={false}>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Product</TableHead>
                      <TableHead>Market &amp; Operator</TableHead>
                      <TableHead>Eligibility</TableHead>
                      <TableHead className="text-right">Min Bid</TableHead>
                      <TableHead className="text-right">Offered Up / Down</TableHead>
                      <TableHead className="text-right">Est. Value</TableHead>
                      <TableHead>Qualification &amp; Reasons</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {result.offers.map((offer) => (
                      <TableRow key={offer.service_key}>
                        <TableCell className="font-semibold">
                          <div className="flex items-center gap-1.5">
                            <span>{offer.product_code}</span>
                            {offer.symmetric_required && (
                              <Badge variant="outline" size="xs">
                                Sym
                              </Badge>
                            )}
                          </div>
                        </TableCell>
                        <TableCell>
                          <div className="flex flex-col">
                            <span className="font-medium text-(--text-default)">{offer.market_name}</span>
                            <Text as="span" variant="caption" tone="soft">
                              FAT ≤ {offer.max_activation_time_s}s · {offer.min_sustained_minutes} min hold
                            </Text>
                          </div>
                        </TableCell>
                        <TableCell>
                          <Badge variant={offer.eligible ? 'success' : 'neutral'} size="sm">
                            {offer.eligible ? 'Eligible' : 'Ineligible'}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {offer.min_bid_mw.toFixed(2)} MW
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {offer.eligible
                            ? `+${formatKw(offer.offered_up_kw)} / −${formatKw(offer.offered_down_kw)} kW`
                            : '0.0 / 0.0 kW'}
                        </TableCell>
                        <TableCell className="text-right font-mono font-medium">
                          €{formatEur(offer.estimated_revenue_eur)}
                        </TableCell>
                        <TableCell className="max-w-md whitespace-normal">
                          {offer.eligible ? (
                            <div className="flex items-center gap-1.5 text-(--success-foreground)">
                              <CheckCircle2 className="size-3.5 shrink-0" aria-hidden="true" />
                              <span>
                                Qualified ({offer.eligible_directions.join(', ')}) ·{' '}
                                {offer.activation_window_steps.length} active intervals
                              </span>
                            </div>
                          ) : (
                            <ul className="space-y-0.5 text-(--text-soft)">
                              {offer.ineligibility_reasons.map((reason, idx) => (
                                <li key={idx}>{reason}</li>
                              ))}
                            </ul>
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              ) : (
                <EmptyState
                  size="compact"
                  icon={<Gauge aria-hidden="true" />}
                  title="Run a computation to inspect market eligibility"
                />
              )}
            </CardContent>
          </Card>

          {/* Recommended Non-Overlapping Market Stack */}
          {result && result.recommended_stack.length > 0 && (
            <Card as="section" rounded="xl" className="border-(--border-default) shadow-none">
              <CardHeader
                action={
                  <Badge variant="brand" size="sm">
                    Total €{formatEur(result.total_estimated_revenue_eur)}
                  </Badge>
                }
              >
                <CardTitle>Recommended Non-Overlapping Market Stack</CardTitle>
                <CardDescription>
                  Prioritized capacity allocation across eligible markets without double-counting conservative upward or downward power headroom.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
                  {result.recommended_stack.map((item) => (
                    <Card
                      key={item.service_key}
                      surface="subtle"
                      rounded="lg"
                      className="border-(--border-subtle) shadow-none"
                    >
                      <CardContent className="flex flex-col gap-1.5 p-4">
                        <div className="flex items-center justify-between gap-2">
                          <Badge variant="brand" size="sm">
                            {item.product_code}
                          </Badge>
                          <Text as="span" className="font-mono text-sm font-semibold">
                            €{formatEur(item.estimated_revenue_eur)}
                          </Text>
                        </div>
                        <Text as="p" size="sm" weight="medium">
                          {item.market_name}
                        </Text>
                        <Text as="p" variant="caption" tone="soft">
                          {item.rationale}
                        </Text>
                      </CardContent>
                    </Card>
                  ))}
                </div>
              </CardContent>
            </Card>
          )}

          {/* Per-Asset Contribution Breakdown */}
          <Card as="section" rounded="xl" className="border-(--border-default) shadow-none">
            <CardHeader>
              <CardTitle>Per-Asset Contribution Breakdown</CardTitle>
              <CardDescription>
                Individual DER asset contributions from your database environment to the aggregated conservative Flexibility Region.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {result && result.flexibility_region.per_asset_contributions.length > 0 ? (
                <Table framed scrollable={false}>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Asset</TableHead>
                      <TableHead>Type</TableHead>
                      <TableHead className="text-right">Rated Power</TableHead>
                      <TableHead className="text-right">Storage</TableHead>
                      <TableHead className="text-right">Response</TableHead>
                      <TableHead className="text-right">Peak Up</TableHead>
                      <TableHead className="text-right">Peak Down</TableHead>
                      <TableHead className="text-right">Energy Up / Down</TableHead>
                      <TableHead className="text-right">Share (Up / Down)</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {result.flexibility_region.per_asset_contributions.map((asset) => (
                      <TableRow key={asset.asset_id}>
                        <TableCell className="font-medium text-(--text-default)">
                          {asset.asset_name}
                        </TableCell>
                        <TableCell>
                          <Badge variant="neutral" size="xs">
                            {ASSET_TYPE_LABELS[asset.asset_type] ?? asset.asset_type}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {formatKw(asset.capacity_kw)} kW
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {asset.storage_kwh !== null ? `${formatKw(asset.storage_kwh)} kWh` : '—'}
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {asset.response_time_s}s
                        </TableCell>
                        <TableCell className="text-right font-mono text-(--success-foreground)">
                          +{formatKw(asset.peak_up_kw)} kW
                        </TableCell>
                        <TableCell className="text-right font-mono text-(--info-foreground)">
                          −{formatKw(asset.peak_down_kw)} kW
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {formatKw(asset.energy_up_kwh)} / {formatKw(asset.energy_down_kwh)} kWh
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {asset.share_of_up_pct.toFixed(1)}% / {asset.share_of_down_pct.toFixed(1)}%
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              ) : (
                <EmptyState
                  size="compact"
                  icon={<Activity aria-hidden="true" />}
                  title={result ? 'No DER assets in this environment' : 'Run a computation to see what each asset contributes'}
                  description={
                    result
                      ? 'Add batteries, solar PV, EV chargers, heat pumps, or CHP units to inspect per-asset flexibility contributions.'
                      : undefined
                  }
                />
              )}
            </CardContent>
          </Card>
        </>
      )}
    </DashboardPageShell>
  )
}
