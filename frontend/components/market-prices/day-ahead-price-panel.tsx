'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'
import type { EChartsOption } from 'echarts'
import {
  Activity,
  ArrowDown,
  ArrowLeft,
  CheckCircle2,
  Database,
  Euro,
  RefreshCw,
  TrendingDown,
  TrendingUp,
} from '@/components/ui/solar-icons'
import { EChartsBase } from '@/components/charts/echarts-base'
import { DashboardPageShell } from '@/components/layout'
import { RESOURCE_HREF } from '@/components/layout/resource-tabs'
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  ChartCard,
  DatePicker,
  EmptyState,
  FadeIn,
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
  SkeletonTable,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
  parseLocalDateString,
  toLocalDateString,
  toast,
} from '@/components/ui'
import { useChartTheme, withAlpha } from '@/hooks/use-chart-theme'
import {
  ApiError,
  getBiddingZones,
  getDayAheadPrices,
  saveDayAheadAsTariffDataset,
  type BiddingZone,
  type DayAheadPriceResolution,
  type DayAheadPriceSeries,
  type SaveTariffDatasetResponse,
} from '@/lib/api'

const FALLBACK_ZONES: BiddingZone[] = [
  { code: 'NL', name: 'Netherlands', country: 'NL', eic: '10YNL----------L', currency: 'EUR', default_resolution_minutes: 15 },
  { code: 'BE', name: 'Belgium', country: 'BE', eic: '10YBE----------2', currency: 'EUR', default_resolution_minutes: 15 },
  { code: 'SE1', name: 'Sweden SE1 (Lulea)', country: 'SE', eic: '10Y1001A1001A44P', currency: 'EUR', default_resolution_minutes: 15 },
  { code: 'SE2', name: 'Sweden SE2 (Sundsvall)', country: 'SE', eic: '10Y1001A1001A45N', currency: 'EUR', default_resolution_minutes: 15 },
  { code: 'SE3', name: 'Sweden SE3 (Stockholm)', country: 'SE', eic: '10Y1001A1001A46L', currency: 'EUR', default_resolution_minutes: 15 },
  { code: 'SE4', name: 'Sweden SE4 (Malmo)', country: 'SE', eic: '10Y1001A1001A47J', currency: 'EUR', default_resolution_minutes: 15 },
  { code: 'DE-LU', name: 'Germany / Luxembourg', country: 'DE', eic: '10Y1001A1001A82H', currency: 'EUR', default_resolution_minutes: 15 },
]

const PAGE_SIZE = 24

function formatIsoDate(date: Date): string {
  const year = date.getUTCFullYear()
  const month = String(date.getUTCMonth() + 1).padStart(2, '0')
  const day = String(date.getUTCDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

function getDefaultDateWindow(): { start: string; end: string } {
  const now = new Date()
  const end = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() - 1))
  const start = new Date(end.getTime() - 2 * 86_400_000)
  return { start: formatIsoDate(start), end: formatIsoDate(end) }
}

function formatEurMwh(value: number): string {
  return `€${value.toFixed(2)}`
}

function formatEurKwh(value: number): string {
  return `€${value.toFixed(4)}`
}

function formatUtcTick(iso: string): string {
  // "2026-05-01T14:15:00Z" -> "05-01 14:15"
  return iso.length >= 16 ? `${iso.slice(5, 10)} ${iso.slice(11, 16)}` : iso
}

function describeError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 502) {
      return `Upstream day-ahead price feed is currently unavailable (${err.message}). No synthetic fallback data is shown.`
    }
    return err.message
  }
  if (err instanceof Error && err.message) return err.message
  return 'Failed to reach the day-ahead price feed.'
}

export function DayAheadPricePanel() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? ''
  const chartTheme = useChartTheme()

  const defaultWindow = useMemo(() => getDefaultDateWindow(), [])
  const [zones, setZones] = useState<BiddingZone[]>(FALLBACK_ZONES)
  const [zone, setZone] = useState<string>('NL')
  const [startDate, setStartDate] = useState<string>(defaultWindow.start)
  const [endDate, setEndDate] = useState<string>(defaultWindow.end)
  const [resolution, setResolution] = useState<DayAheadPriceResolution>(15)
  const [datasetName, setDatasetName] = useState<string>('')

  const [series, setSeries] = useState<DayAheadPriceSeries | null>(null)
  const [loading, setLoading] = useState<boolean>(false)
  const [saving, setSaving] = useState<boolean>(false)
  const [error, setError] = useState<string | null>(null)
  const [savedResult, setSavedResult] = useState<SaveTariffDatasetResponse | null>(null)
  const [page, setPage] = useState<number>(0)

  useEffect(() => {
    if (!token) return
    let cancelled = false
    getBiddingZones(token)
      .then((rows) => {
        if (!cancelled && rows.length > 0) setZones(rows)
      })
      .catch(() => {
        // Keep static fallback zone list if metadata endpoint fails transiently.
      })
    return () => {
      cancelled = true
    }
  }, [token])

  const fetchPrices = useCallback(async () => {
    if (!token) return
    setLoading(true)
    setError(null)
    setSavedResult(null)
    try {
      const data = await getDayAheadPrices(
        {
          zone,
          startDate,
          endDate,
          resolutionMinutes: resolution,
        },
        token,
      )
      setSeries(data)
      setPage(0)
    } catch (err) {
      setSeries(null)
      setError(describeError(err))
    } finally {
      setLoading(false)
    }
  }, [token, zone, startDate, endDate, resolution])

  async function handleSaveDataset() {
    if (!token) return
    setSaving(true)
    setError(null)
    try {
      const trimmedName = datasetName.trim()
      const res = await saveDayAheadAsTariffDataset(
        {
          zone,
          start_date: startDate,
          end_date: endDate,
          resolution_minutes: resolution,
          ...(trimmedName ? { name: trimmedName } : {}),
        },
        token,
      )
      setSavedResult(res)
      toast.success(`Saved "${res.dataset.name}" to Library Datasets`)
    } catch (err) {
      const message = describeError(err)
      setError(message)
      toast.error(message)
    } finally {
      setSaving(false)
    }
  }

  const activeZoneMeta = useMemo(
    () => zones.find((z) => z.code === (series?.zone ?? zone)) ?? null,
    [zones, series?.zone, zone],
  )

  const chartOption = useMemo<EChartsOption>(() => {
    if (!series || series.points.length === 0) return {}
    const labels = series.points.map((pt) => formatUtcTick(pt.timestamp))
    const values = series.points.map((pt) => pt.price_eur_mwh)
    const enableZoom = series.points.length > 48

    return {
      animationDuration: 260,
      grid: {
        top: 24,
        right: 20,
        bottom: enableZoom ? 64 : 36,
        left: 60,
      },
      tooltip: {
        trigger: 'axis',
        backgroundColor: chartTheme.tooltipBg,
        borderColor: chartTheme.tooltipBorder,
        textStyle: { color: chartTheme.tooltipText, fontSize: 12 },
        formatter: (params: unknown) => {
          const items = Array.isArray(params) ? params : [params]
          const first = items[0] as { dataIndex?: number } | undefined
          const idx = first?.dataIndex ?? -1
          const pt = idx >= 0 ? series.points[idx] : undefined
          if (!pt) return ''
          return [
            `<div style="font-family:${chartTheme.monoFont};font-size:11px;margin-bottom:4px;">${pt.timestamp}</div>`,
            `<div style="font-family:${chartTheme.monoFont};font-weight:600;">${formatEurMwh(pt.price_eur_mwh)} / MWh</div>`,
            `<div style="font-family:${chartTheme.monoFont};opacity:0.8;">${formatEurKwh(pt.price_eur_kwh)} / kWh</div>`,
          ].join('')
        },
      },
      xAxis: {
        type: 'category',
        data: labels,
        boundaryGap: false,
        axisLine: { lineStyle: { color: chartTheme.borderColor } },
        axisLabel: {
          color: chartTheme.axisColor,
          fontFamily: chartTheme.monoFont,
          fontSize: 11,
        },
      },
      yAxis: {
        type: 'value',
        name: `${series.currency} / MWh`,
        nameTextStyle: { color: chartTheme.axisColor, fontSize: 11 },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
        axisLabel: {
          color: chartTheme.axisColor,
          fontFamily: chartTheme.monoFont,
          fontSize: 11,
        },
      },
      ...(enableZoom
        ? {
            dataZoom: [
              { type: 'inside', throttle: 50 },
              {
                type: 'slider',
                height: 18,
                bottom: 10,
                borderColor: chartTheme.borderColor,
                fillerColor: withAlpha(chartTheme.accent, 0.16),
                textStyle: { color: chartTheme.axisColor, fontSize: 10 },
              },
            ],
          }
        : {}),
      series: [
        {
          id: 'day-ahead-price',
          name: `${series.zone} Day-Ahead`,
          type: 'line',
          step: 'end',
          showSymbol: series.points.length <= 48,
          symbolSize: 4,
          data: values,
          lineStyle: { color: chartTheme.accent, width: 2 },
          itemStyle: { color: chartTheme.accent },
          areaStyle: { color: withAlpha(chartTheme.accent, 0.12) },
          markLine: {
            silent: true,
            symbol: ['none', 'none'],
            lineStyle: { color: chartTheme.danger, type: 'dashed', width: 1 },
            label: {
              formatter: '0 €/MWh',
              color: chartTheme.danger,
              fontSize: 10,
              position: 'insideEndTop',
            },
            data: [{ yAxis: 0 }],
          },
        },
      ],
    }
  }, [series, chartTheme])

  const totalPoints = series?.points.length ?? 0
  const totalPages = Math.max(1, Math.ceil(totalPoints / PAGE_SIZE))
  const safePage = Math.min(page, totalPages - 1)
  const visiblePoints = useMemo(() => {
    if (!series) return []
    const offset = safePage * PAGE_SIZE
    return series.points.slice(offset, offset + PAGE_SIZE)
  }, [series, safePage])

  const summary = series?.summary ?? null
  const reduceMotion = useReducedMotion()

  return (
    <DashboardPageShell
      header={
        <PageHeader
          size="sm"
          title="Day-ahead market prices"
          description="Fetch EPEX and ENTSO-E day-ahead electricity spot prices by bidding zone and save as tariff datasets."
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <Button asChild variant="outline" size="sm" className="h-8 gap-1.5 rounded-[7px] px-3 text-xs [&_svg]:size-3.5">
                <Link href={RESOURCE_HREF.datasets} animation="none">
                  <ArrowLeft aria-hidden="true" />
                  Library datasets
                </Link>
              </Button>
              <Button
                type="button"
                size="sm"
                className="h-8 gap-1.5 rounded-[7px] px-3 text-xs [&_svg]:size-3.5"
                disabled={!token || saving || loading || !startDate || !endDate}
                onClick={() => void handleSaveDataset()}
              >
                <Database aria-hidden="true" />
                {saving ? 'Saving tariff…' : 'Save as tariff dataset'}
              </Button>
            </div>
          }
          stats={[
            {
              label: 'Mean price',
              value: summary ? `${formatEurMwh(summary.mean_eur_mwh)}` : '—',
              sublabel: summary ? `${formatEurKwh(summary.mean_eur_mwh / 1000)} / kWh` : 'EUR / MWh average',
              icon: <Euro />,
              tone: 'blue',
            },
            {
              label: 'Min / Max',
              value: summary ? `${summary.min_eur_mwh.toFixed(1)} – ${summary.max_eur_mwh.toFixed(1)}` : '—',
              sublabel: 'EUR / MWh bounds',
              icon: <TrendingUp />,
              tone: 'success',
            },
            {
              label: 'Peak spread',
              value: summary ? `${formatEurMwh(summary.peak_spread_eur_mwh)}` : '—',
              sublabel: 'Arbitrage headroom',
              icon: <Activity />,
              tone: 'brand',
            },
            {
              label: 'Negative intervals',
              value: summary ? summary.negative_price_steps : '—',
              sublabel: summary ? `of ${summary.step_count.toLocaleString()} intervals (< €0)` : 'Sub-zero spot steps',
              icon: <TrendingDown />,
              tone: 'warning',
            },
          ]}
        />
      }
    >
      <Card className="relative overflow-hidden">
        <AnimatePresence>
          {loading && (
            <motion.div
              aria-hidden="true"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: reduceMotion ? 0 : 0.16 }}
              className="pointer-events-none absolute inset-x-0 top-0 h-0.5 overflow-hidden bg-(--border-subtle)"
            >
              <motion.div
                className="h-full w-1/3 rounded-full bg-(--interactive-primary-bg)"
                animate={reduceMotion ? undefined : { x: ['-100%', '400%'] }}
                transition={{ duration: 1.15, repeat: Infinity, ease: 'easeInOut' }}
              />
            </motion.div>
          )}
        </AnimatePresence>
        <CardHeader>
          <CardTitle>Feed query &amp; tariff export</CardTitle>
          <CardDescription>
            Select a European bidding zone, inclusive UTC date range (max 366 days), and settlement cadence.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-5">
            <Field>
              <FieldLabel htmlFor="bidding-zone-select">Bidding zone</FieldLabel>
              <Select value={zone} onValueChange={setZone}>
                <SelectTrigger id="bidding-zone-select">
                  <SelectValue placeholder="Select zone" />
                </SelectTrigger>
                <SelectContent>
                  {zones.map((z) => (
                    <SelectItem key={z.code} value={z.code}>
                      {z.code} — {z.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>

            <Field>
              <FieldLabel htmlFor="price-start-date">Start date (UTC)</FieldLabel>
              <DatePicker
                id="price-start-date"
                value={parseLocalDateString(startDate)}
                onChange={(d) => {
                  if (d) setStartDate(toLocalDateString(d))
                }}
                placeholder="Start date"
                disabled={loading}
              />
            </Field>

            <Field>
              <FieldLabel htmlFor="price-end-date">End date (UTC)</FieldLabel>
              <DatePicker
                id="price-end-date"
                value={parseLocalDateString(endDate)}
                onChange={(d) => {
                  if (d) setEndDate(toLocalDateString(d))
                }}
                placeholder="End date"
                disabled={loading}
              />
            </Field>

            <Field>
              <FieldLabel htmlFor="price-resolution-select">Resolution</FieldLabel>
              <Select
                value={String(resolution)}
                onValueChange={(val) => setResolution(val === '60' ? 60 : 15)}
              >
                <SelectTrigger id="price-resolution-select">
                  <SelectValue placeholder="Resolution" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="15">15 min (quarter-hourly)</SelectItem>
                  <SelectItem value="60">60 min (hourly)</SelectItem>
                </SelectContent>
              </Select>
            </Field>

            <Field>
              <FieldLabel htmlFor="tariff-dataset-name">Dataset name (optional)</FieldLabel>
              <Input
                id="tariff-dataset-name"
                type="text"
                placeholder={`Day-Ahead ${zone} (${startDate})`}
                value={datasetName}
                onChange={(e) => setDatasetName(e.target.value)}
              />
            </Field>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-(--border-subtle) pt-3">
            <div className="flex flex-wrap items-center gap-1.5">
              {activeZoneMeta && (
                <Badge variant="outline" size="sm">
                  EIC {activeZoneMeta.eic}
                </Badge>
              )}
              {series && (
                <>
                  <Badge variant={series.cached ? 'info' : 'success'} size="sm">
                    {series.cached ? 'LRU cache hit' : 'Live upstream fetch'}
                  </Badge>
                  <Badge variant="outline" size="sm">
                    {series.resolution_minutes} min output (native {series.native_resolution_minutes} min)
                  </Badge>
                  <Badge variant="outline" size="sm">
                    {series.source}
                  </Badge>
                </>
              )}
            </div>

            <div className="flex items-center gap-2">
              <Button
                type="button"
                size="sm"
                disabled={!token || loading || !startDate || !endDate}
                onClick={() => void fetchPrices()}
              >
                <RefreshCw aria-hidden="true" className={loading ? 'animate-spin motion-reduce:animate-none' : undefined} />
                {loading ? 'Fetching prices…' : 'Fetch Prices'}
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      {error && (
        <Alert
          variant="danger"
          aria-live="assertive"
          title="Unable to load day-ahead prices"
          description={error}
          action={
            <Button type="button" variant="outline" size="sm" onClick={() => void fetchPrices()}>
              Retry
            </Button>
          }
        />
      )}

      {savedResult && (
        <Alert
          variant="success"
          title="Tariff dataset saved to library"
          description={`Stored ${savedResult.step_count.toLocaleString()} intervals (${savedResult.resolution_minutes}-min resolution) as "${savedResult.dataset.name}".`}
          action={
            <Button asChild variant="outline" size="sm">
              <Link href={`${RESOURCE_HREF.datasets}?datasetId=${savedResult.dataset.id}`} animation="none">
                <CheckCircle2 aria-hidden="true" className="size-3.5" />
                Inspect in Datasets
              </Link>
            </Button>
          }
        />
      )}

      <ChartCard
        title={series ? `${series.zone} Day-Ahead Spot Price Profile` : 'Day-Ahead Spot Price Profile'}
        description={
          series
            ? `${series.start_date} to ${series.end_date} · ${series.summary.step_count.toLocaleString()} intervals (${series.currency}/MWh, dashed zero line)`
            : 'Click "Fetch Prices" to load real EPEX / ENTSO-E day-ahead prices.'
        }
        height={320}
        loading={loading}
        error={error}
        onRetry={() => void fetchPrices()}
        empty={!series && !loading && !error ? 'Select a bidding zone and date range, then click Fetch Prices.' : false}
      >
        {series && <EChartsBase option={chartOption} height={320} />}
      </ChartCard>

      <Card>
        <CardHeader
          action={
            series && totalPages > 1 ? (
              <div className="flex items-center gap-2">
                <Text as="span" mono tone="muted" className="text-xs">
                  Page {safePage + 1} / {totalPages}
                </Text>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={safePage === 0}
                  onClick={() => setPage((p) => Math.max(0, p - 1))}
                >
                  Previous
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={safePage >= totalPages - 1}
                  onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
                >
                  Next
                </Button>
              </div>
            ) : undefined
          }
        >
          <CardTitle>Interval price schedule</CardTitle>
          <CardDescription>
            {series
              ? `Showing ${visiblePoints.length} of ${totalPoints.toLocaleString()} UTC settlement intervals.`
              : 'Fetched settlement intervals will appear here in EUR/MWh and EUR/kWh.'}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {loading ? (
            <SkeletonTable rows={6} columns={4} />
          ) : series && visiblePoints.length > 0 ? (
            <FadeIn key={`${series.zone}-${series.start_date}-${series.end_date}-${safePage}`} y={6} duration={0.2}>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Timestamp (UTC)</TableHead>
                    <TableHead numeric>Price ({series.currency}/MWh)</TableHead>
                    <TableHead numeric>Price ({series.currency}/kWh)</TableHead>
                    <TableHead numeric>Signal</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {visiblePoints.map((pt) => {
                    const isNegative = pt.price_eur_mwh < 0
                    return (
                      <TableRow key={pt.timestamp}>
                        <TableCell className="font-mono text-xs">{pt.timestamp}</TableCell>
                        <TableCell className="text-right font-mono text-xs">
                          {formatEurMwh(pt.price_eur_mwh)}
                        </TableCell>
                        <TableCell className="text-right font-mono text-xs">
                          {formatEurKwh(pt.price_eur_kwh)}
                        </TableCell>
                        <TableCell className="text-right">
                          {isNegative ? (
                            <Badge variant="warning" size="sm">
                              <ArrowDown aria-hidden="true" className="size-3" />
                              Negative
                            </Badge>
                          ) : (
                            <Badge variant="outline" size="sm">
                              Positive
                            </Badge>
                          )}
                        </TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
            </FadeIn>
          ) : (
            <EmptyState
              variant="dashed"
              size="compact"
              icon={<Euro aria-hidden="true" />}
              title="No price intervals loaded"
              description="Query a European bidding zone above to inspect real day-ahead spot prices."
            />
          )}
        </CardContent>
      </Card>
    </DashboardPageShell>
  )
}
