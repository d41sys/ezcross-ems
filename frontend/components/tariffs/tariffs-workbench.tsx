'use client'

import { useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'
import {
  BarChart3,
  Calculator,
  Clock,
  Euro,
  FileSpreadsheet,
  Plus,
  RefreshCw,
  Trash2,
  TrendingDown,
  Upload,
  Zap,
} from '@/components/ui/solar-icons'

import { EChartsBase } from '@/components/charts/echarts-base'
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
  CardStat,
  CardTitle,
  ChartCard,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  Field,
  FieldDescription,
  FieldLabel,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
  Textarea,
  toast,
  useFilePicker,
} from '@/components/ui'
import { useChartTheme } from '@/hooks/use-chart-theme'
import {
  compareTariffBill,
  createTariff,
  deleteTariff,
  getTariffs,
  importTariffCsv,
  importTariffCsvFile,
  type TariffBillCompareResult,
  type TariffCountry,
  type TariffProfile,
  type TariffType,
  type TariffWindowRule,
} from '@/lib/api/tariffs'
import { TariffsLoading } from '@/components/tariffs/tariffs-loading'

const TARIFF_TYPE_LABELS: Record<TariffType, string> = {
  tou_windows: 'ToU Windows',
  dynamic_strip: 'Dynamic Strip',
  be_vreg: 'BE VREG',
  se_effektavgift: 'SE Effektavgift',
  nl_kwmax: 'NL kWmax',
}

const SAMPLE_CSV_STRIP = [
  'timestamp,import_price_eur_kwh,export_price_eur_kwh',
  '2026-06-01T00:00:00Z,0.11,0.05',
  '2026-06-01T01:00:00Z,0.10,0.05',
  '2026-06-01T02:00:00Z,0.09,0.04',
  '2026-06-01T03:00:00Z,0.09,0.04',
  '2026-06-01T04:00:00Z,0.10,0.05',
  '2026-06-01T05:00:00Z,0.13,0.06',
  '2026-06-01T06:00:00Z,0.18,0.07',
  '2026-06-01T07:00:00Z,0.24,0.08',
  '2026-06-01T08:00:00Z,0.26,0.08',
  '2026-06-01T09:00:00Z,0.21,0.07',
  '2026-06-01T10:00:00Z,0.16,0.06',
  '2026-06-01T11:00:00Z,0.10,0.04',
  '2026-06-01T12:00:00Z,0.08,0.03',
  '2026-06-01T13:00:00Z,0.07,0.03',
  '2026-06-01T14:00:00Z,0.09,0.04',
  '2026-06-01T15:00:00Z,0.15,0.06',
  '2026-06-01T16:00:00Z,0.23,0.07',
  '2026-06-01T17:00:00Z,0.34,0.09',
  '2026-06-01T18:00:00Z,0.41,0.10',
  '2026-06-01T19:00:00Z,0.38,0.09',
  '2026-06-01T20:00:00Z,0.31,0.08',
  '2026-06-01T21:00:00Z,0.22,0.07',
  '2026-06-01T22:00:00Z,0.16,0.06',
  '2026-06-01T23:00:00Z,0.13,0.05',
].join('\n')

const DEFAULT_BASELINE_24H =
  '2.8, 2.5, 2.4, 2.4, 2.6, 3.2, 4.5, 6.2, 5.8, 4.4, 3.6, 2.2, 1.8, 1.9, 2.4, 3.8, 6.4, 14.5, 16.2, 13.8, 9.4, 5.6, 3.9, 3.1'
const DEFAULT_CONTROLLED_24H =
  '4.8, 4.6, 4.5, 4.4, 3.8, 3.4, 4.5, 5.8, 5.4, 4.4, 3.6, 2.2, 1.8, 1.9, 2.4, 3.8, 5.6, 8.2, 8.4, 7.9, 6.8, 5.2, 3.9, 3.1'
const DEFAULT_EXPORT_24H =
  '0, 0, 0, 0, 0, 0, 0, 0, 0, 0.5, 1.8, 3.2, 3.8, 3.5, 2.1, 0.6, 0, 0, 0, 0, 0, 0, 0, 0'

function parseNumberList(raw: string): number[] | null {
  const parts = raw
    .split(/[\s,;]+/)
    .map((item) => item.trim())
    .filter(Boolean)
  if (parts.length === 0) return null
  const values: number[] = []
  for (const part of parts) {
    const parsed = Number(part)
    if (!Number.isFinite(parsed) || parsed < 0) return null
    values.push(parsed)
  }
  return values
}

function formatEur(value: number): string {
  return `€${value.toFixed(2)}`
}

export function TariffsWorkbench() {
  const { data: session, status } = useSession()
  const token = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [tariffs, setTariffs] = useState<TariffProfile[]>([])
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [reloadKey, setReloadKey] = useState(0)
  const [error, setError] = useState<string | null>(null)

  // Create tariff modal state
  const [createOpen, setCreateOpen] = useState(false)
  const [creating, setCreating] = useState(false)
  const [newName, setNewName] = useState('')
  const [newCountry, setNewCountry] = useState<TariffCountry>('NL')
  const [newType, setNewType] = useState<TariffType>('tou_windows')
  const [newDemandCharge, setNewDemandCharge] = useState('8.5')
  const [newFixedMonthly, setNewFixedMonthly] = useState('22.0')
  const [newFeedIn, setNewFeedIn] = useState('0.07')
  const [newBaseRate, setNewBaseRate] = useState('0.18')
  const [newWindows, setNewWindows] = useState<TariffWindowRule[]>([
    { label: 'Evening Peak', start_hour: 17, end_hour: 21, rate_eur_per_kwh: 0.38 },
    { label: 'Night Off-Peak', start_hour: 23, end_hour: 6, rate_eur_per_kwh: 0.11 },
  ])
  const [newContractedKw, setNewContractedKw] = useState('10.0')
  const [newSalderingRatio, setNewSalderingRatio] = useState('1.0')
  const [newMinPeakKw, setNewMinPeakKw] = useState('2.5')
  const [newTopK, setNewTopK] = useState('3')
  const [newOffPeakWeight, setNewOffPeakWeight] = useState('0.5')

  // CSV price-strip import state
  const [csvName, setCsvName] = useState('EPEX Spot 24h Strip')
  const [csvCountry, setCsvCountry] = useState<TariffCountry>('NL')
  const [csvDemandCharge, setCsvDemandCharge] = useState('6.0')
  const [csvFeedIn, setCsvFeedIn] = useState('0.07')
  const [csvContent, setCsvContent] = useState(SAMPLE_CSV_STRIP)
  const [csvFile, setCsvFile] = useState<File | null>(null)
  const [importingCsv, setImportingCsv] = useState(false)

  // Baseline vs controlled billing calculator state
  const [baselineInput, setBaselineInput] = useState(DEFAULT_BASELINE_24H)
  const [controlledInput, setControlledInput] = useState(DEFAULT_CONTROLLED_24H)
  const [exportInput, setExportInput] = useState(DEFAULT_EXPORT_24H)
  const [dtHours, setDtHours] = useState('1')
  const [comparing, setComparing] = useState(false)
  const [compareResult, setCompareResult] = useState<TariffBillCompareResult | null>(null)
  const [compareError, setCompareError] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<number | null>(null)

  const filePicker = useFilePicker({
    accept: '.csv,text/csv',
    maxSize: 10 * 1024 * 1024,
    inputLabel: 'Upload CSV price strip',
    onSelect: (file) => {
      setCsvFile(file)
      if (!csvName.trim()) {
        setCsvName(file.name.replace(/\.csv$/i, ''))
      }
    },
  })

  useEffect(() => {
    if (status !== 'authenticated' || !token) return
    let active = true
    getTariffs(token)
      .then((items) => {
        if (!active) return
        setError(null)
        setTariffs(items)
        setSelectedId((prev) => {
          if (prev !== null && items.some((item) => item.id === prev)) return prev
          return items[0]?.id ?? null
        })
      })
      .catch((err) => {
        if (!active) return
        setError(err instanceof Error ? err.message : 'Failed to load tariff profiles')
      })
      .finally(() => {
        if (active) setLoaded(true)
      })
    return () => {
      active = false
    }
  }, [status, token, reloadKey])

  const selectedTariff = useMemo(
    () => tariffs.find((item) => item.id === selectedId) ?? null,
    [tariffs, selectedId],
  )

  const handleCreateTariff = async () => {
    if (!token) return
    if (!newName.trim()) {
      toast.error('Enter a tariff name')
      return
    }
    const demandCharge = Number(newDemandCharge)
    const fixedMonthly = Number(newFixedMonthly)
    const feedIn = Number(newFeedIn)
    if (!Number.isFinite(demandCharge) || demandCharge < 0) {
      toast.error('Demand charge must be a non-negative number')
      return
    }
    if (!Number.isFinite(fixedMonthly) || fixedMonthly < 0) {
      toast.error('Fixed monthly fee must be a non-negative number')
      return
    }
    if (!Number.isFinite(feedIn)) {
      toast.error('Feed-in rate must be a finite number')
      return
    }

    const config_json: Record<string, unknown> = {}
    if (newType === 'tou_windows') {
      config_json.base_rate_eur_per_kwh = Number(newBaseRate) || 0.18
      config_json.windows = newWindows
    } else if (newType === 'nl_kwmax') {
      config_json.contracted_kw = Number(newContractedKw) || 10.0
      config_json.saldering_ratio = Math.min(1, Math.max(0, Number(newSalderingRatio) || 0))
    } else if (newType === 'be_vreg') {
      config_json.min_billing_peak_kw = Number(newMinPeakKw) || 2.5
    } else if (newType === 'se_effektavgift') {
      config_json.top_k = Math.max(1, Math.round(Number(newTopK) || 3))
      config_json.off_peak_weight = Math.max(0, Number(newOffPeakWeight) || 0.5)
    }

    setCreating(true)
    try {
      const created = await createTariff(
        {
          name: newName.trim(),
          country: newCountry,
          tariff_type: newType,
          demand_charge_eur_per_kw: demandCharge,
          fixed_monthly_eur: fixedMonthly,
          feed_in_eur_per_kwh: feedIn,
          config_json,
        },
        token,
      )
      setTariffs((prev) => [created, ...prev])
      setSelectedId(created.id)
      setCreateOpen(false)
      setNewName('')
      toast.success(`Created tariff "${created.name}"`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to create tariff')
    } finally {
      setCreating(false)
    }
  }

  const handleDeleteTariff = async (id: number) => {
    if (!token) return
    setDeletingId(id)
    try {
      await deleteTariff(id, token)
      setTariffs((prev) => {
        const next = prev.filter((item) => item.id !== id)
        if (selectedId === id) {
          setSelectedId(next[0]?.id ?? null)
          setCompareResult(null)
        }
        return next
      })
      toast.success('Tariff profile deleted')
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to delete tariff')
    } finally {
      setDeletingId(null)
    }
  }

  const handleImportCsv = async () => {
    if (!token) return
    if (!csvName.trim()) {
      toast.error('Enter a name for the CSV price strip')
      return
    }
    const demandCharge = Number(csvDemandCharge)
    const feedIn = Number(csvFeedIn)
    if (!Number.isFinite(demandCharge) || demandCharge < 0) {
      toast.error('Demand charge must be >= 0')
      return
    }

    setImportingCsv(true)
    try {
      const res = csvFile
        ? await importTariffCsvFile(
            csvFile,
            {
              name: csvName.trim(),
              country: csvCountry,
              demand_charge_eur_per_kw: demandCharge,
              feed_in_eur_per_kwh: Number.isFinite(feedIn) ? feedIn : 0.07,
            },
            token,
          )
        : await importTariffCsv(
            {
              name: csvName.trim(),
              country: csvCountry,
              csv_content: csvContent,
              demand_charge_eur_per_kw: demandCharge,
              feed_in_eur_per_kwh: Number.isFinite(feedIn) ? feedIn : 0.07,
            },
            token,
          )

      setTariffs((prev) => [res.tariff, ...prev])
      setSelectedId(res.tariff.id)
      setCsvFile(null)
      toast.success(
        `Imported ${res.row_count} prices (${res.min_price_eur_per_kwh.toFixed(3)}–${res.max_price_eur_per_kwh.toFixed(3)} EUR/kWh)`,
      )
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'CSV import failed')
    } finally {
      setImportingCsv(false)
    }
  }

  const handleRunComparison = async () => {
    if (!token || !selectedTariff) return
    const baseline = parseNumberList(baselineInput)
    const controlled = parseNumberList(controlledInput)
    const exportSeries = exportInput.trim() ? parseNumberList(exportInput) : null
    const parsedDt = Number(dtHours)

    if (!baseline || !controlled) {
      setCompareError('Baseline and controlled profiles must be non-negative numeric series.')
      return
    }
    if (baseline.length !== controlled.length) {
      setCompareError(
        `Baseline (${baseline.length} steps) and controlled (${controlled.length} steps) must have the same length.`,
      )
      return
    }
    if (exportSeries && exportSeries.length !== baseline.length) {
      setCompareError(
        `Export profile (${exportSeries.length} steps) must match import length (${baseline.length} steps).`,
      )
      return
    }
    if (!Number.isFinite(parsedDt) || parsedDt <= 0) {
      setCompareError('Timestep duration (dt hours) must be positive.')
      return
    }

    setComparing(true)
    setCompareError(null)
    try {
      const result = await compareTariffBill(
        selectedTariff.id,
        {
          baseline_import_kw: baseline,
          controlled_import_kw: controlled,
          baseline_export_kw: exportSeries ?? undefined,
          controlled_export_kw: exportSeries ?? undefined,
          dt_hours: parsedDt,
        },
        token,
      )
      setCompareResult(result)
    } catch (err) {
      setCompareError(err instanceof Error ? err.message : 'Billing comparison failed')
    } finally {
      setComparing(false)
    }
  }

  const chartOption = useMemo<EChartsOption>(() => {
    if (!compareResult) return {}
    const { baseline, controlled } = compareResult
    return {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        backgroundColor: chartTheme.tooltipBg,
        borderColor: chartTheme.tooltipBorder,
        textStyle: { color: chartTheme.tooltipText, fontFamily: chartTheme.monoFont },
      },
      legend: {
        bottom: 0,
        textStyle: { color: chartTheme.axisColor },
      },
      grid: { top: 20, right: 20, bottom: 48, left: 60 },
      xAxis: {
        type: 'category',
        data: ['Baseline', 'Controlled'],
        axisLabel: { color: chartTheme.textColor },
        axisLine: { lineStyle: { color: chartTheme.borderColor } },
      },
      yAxis: {
        type: 'value',
        name: compareResult.currency,
        nameTextStyle: { color: chartTheme.axisColor },
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'Energy charge',
          type: 'bar',
          stack: 'bill',
          barMaxWidth: 56,
          itemStyle: { color: chartTheme.status.blue },
          data: [baseline.energy_cost_eur, controlled.energy_cost_eur],
        },
        {
          name: 'Capacity / demand charge',
          type: 'bar',
          stack: 'bill',
          barMaxWidth: 56,
          itemStyle: { color: chartTheme.status.orange },
          data: [baseline.capacity_peak_cost_eur, controlled.capacity_peak_cost_eur],
        },
        {
          name: 'Fixed fee',
          type: 'bar',
          stack: 'bill',
          barMaxWidth: 56,
          itemStyle: { color: chartTheme.status.gray },
          data: [baseline.fixed_cost_eur, controlled.fixed_cost_eur],
        },
        {
          name: 'Energy tax & VAT',
          type: 'bar',
          stack: 'bill',
          barMaxWidth: 56,
          itemStyle: { color: chartTheme.status.yellow },
          data: [
            Number((baseline.tax_levy_eur + baseline.vat_eur).toFixed(4)),
            Number((controlled.tax_levy_eur + controlled.vat_eur).toFixed(4)),
          ],
        },
        {
          name: 'Feed-in credit',
          type: 'bar',
          stack: 'bill',
          barMaxWidth: 56,
          itemStyle: { color: chartTheme.status.emerald },
          data: [-baseline.export_revenue_eur, -controlled.export_revenue_eur],
        },
      ],
    }
  }, [compareResult, chartTheme])

  if (status === 'loading' || (status === 'authenticated' && !loaded)) {
    return <TariffsLoading />
  }

  return (
    <DashboardPageShell>
      <div className="space-y-3">
        <PageHeader
          size="sm"
          title="Structured tariffs"
          description="Manage time-of-use windows, CSV spot price strips, and capacity tariffs for bill comparison."
          actions={
            <div className="flex items-center gap-2">
              <Button variant="outline" size="sm" className="h-8 gap-1.5 rounded-[7px] px-3 text-xs [&_svg]:size-3.5" onClick={() => setReloadKey((k) => k + 1)}>
                <RefreshCw aria-hidden="true" />
                Refresh
              </Button>
              <Button size="sm" className="h-8 gap-1.5 rounded-[7px] px-3 text-xs [&_svg]:size-3.5" onClick={() => setCreateOpen(true)}>
                <Plus aria-hidden="true" />
                New tariff
              </Button>
            </div>
          }
          stats={[
            {
              label: 'Saved profiles',
              value: error && tariffs.length === 0 ? '—' : tariffs.length,
              sublabel: 'In this workspace',
              icon: <Euro />,
              tone: 'blue',
            },
            {
              label: 'Selected tariff',
              value: selectedTariff ? selectedTariff.country : '—',
              sublabel: selectedTariff ? TARIFF_TYPE_LABELS[selectedTariff.tariff_type] : 'None selected',
              icon: <Zap />,
              tone: 'violet',
            },
            {
              label: 'Peak charge',
              value: selectedTariff ? formatEur(selectedTariff.demand_charge_eur_per_kw) : '—',
              unit: selectedTariff ? '/ kW' : undefined,
              sublabel: 'Monthly demand rate',
              icon: <BarChart3 />,
              tone: 'warning',
            },
            {
              label: 'Net bill savings',
              value: compareResult ? formatEur(compareResult.total_savings_eur) : '—',
              sublabel: compareResult ? 'vs baseline profile' : 'Run calculator to compare',
              delta: compareResult ? Number(compareResult.total_savings_pct.toFixed(1)) : undefined,
              tone: 'success',
              icon: <TrendingDown />,
            },
          ]}
        />

        {error && (
          <Alert variant="danger">
            <AlertTitle>Unable to load tariff profiles</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        <div className="grid items-start gap-3 lg:grid-cols-12">
          {/* Left column: Saved profiles & CSV import */}
          <Card className="lg:col-span-5">
            <CardContent className="p-5">
              <Tabs defaultValue="profiles">
                <TabsList className="w-full">
                  <TabsTrigger value="profiles" className="flex-1">
                    Saved Profiles{error && tariffs.length === 0 ? '' : ` (${tariffs.length})`}
                  </TabsTrigger>
                  <TabsTrigger value="csv-import" className="flex-1">
                    CSV Price Strip
                  </TabsTrigger>
                </TabsList>

                <TabsContent value="profiles" className="mt-4 space-y-3">
                  {error && tariffs.length === 0 ? (
                    <EmptyState
                      variant="plain"
                      size="compact"
                      icon={<Euro className="size-5" />}
                      title="Tariffs could not be loaded"
                      description="Your saved profiles are not lost. Try again in a moment."
                      action={
                        <Button size="sm" variant="outline" onClick={() => setReloadKey((k) => k + 1)}>
                          Try again
                        </Button>
                      }
                    />
                  ) : tariffs.length === 0 ? (
                    <EmptyState
                      variant="plain"
                      size="compact"
                      icon={<Euro className="size-5" />}
                      title="No tariff profiles yet"
                      description="Create a Time-of-Use or European capacity tariff, or import a dynamic CSV price strip."
                      action={
                        <Button size="sm" onClick={() => setCreateOpen(true)}>
                          <Plus className="size-4" aria-hidden="true" />
                          Create first tariff
                        </Button>
                      }
                    />
                  ) : (
                  tariffs.map((tariff) => {
                    const isSelected = tariff.id === selectedId
                    const stripCount =
                      typeof tariff.config_json?.row_count === 'number'
                        ? tariff.config_json.row_count
                        : Array.isArray(tariff.config_json?.import_prices_eur_per_kwh)
                          ? tariff.config_json.import_prices_eur_per_kwh.length
                          : null
                    const windowCount = Array.isArray(tariff.config_json?.windows)
                      ? tariff.config_json.windows.length
                      : null

                    return (
                      <Card
                        key={tariff.id}
                        selectable
                        selected={isSelected}
                        onClick={() => {
                          setSelectedId(tariff.id)
                          setCompareResult(null)
                        }}
                      >
                        <CardHeader className="pb-2">
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0 space-y-1">
                              <CardTitle className="truncate text-sm">{tariff.name}</CardTitle>
                              <div className="flex flex-wrap items-center gap-1.5">
                                <Badge variant="brand" size="sm">
                                  {tariff.country}
                                </Badge>
                                <Badge variant="outline" size="sm">
                                  {TARIFF_TYPE_LABELS[tariff.tariff_type]}
                                </Badge>
                                {stripCount !== null && (
                                  <Badge variant="outline" size="sm">
                                    {stripCount} steps
                                  </Badge>
                                )}
                                {windowCount !== null && (
                                  <Badge variant="outline" size="sm">
                                    {windowCount} windows
                                  </Badge>
                                )}
                              </div>
                            </div>
                            <Button
                              variant="ghost"
                              size="icon"
                              className="mr-7 shrink-0"
                              aria-label={`Delete ${tariff.name}`}
                              disabled={deletingId === tariff.id}
                              onClick={(event) => {
                                event.stopPropagation()
                                void handleDeleteTariff(tariff.id)
                              }}
                            >
                              <Trash2 className="size-4" aria-hidden="true" />
                            </Button>
                          </div>
                        </CardHeader>
                        <CardContent className="pt-0">
                          <div className="grid grid-cols-3 gap-2 text-xs text-(--text-muted)">
                            <div>
                              <Text as="span" variant="caption" className="block">
                                Demand
                              </Text>
                              <Text as="span" mono size="xs" weight="medium" tone="default">
                                {formatEur(tariff.demand_charge_eur_per_kw)}/kW
                              </Text>
                            </div>
                            <div>
                              <Text as="span" variant="caption" className="block">
                                Fixed
                              </Text>
                              <Text as="span" mono size="xs" weight="medium" tone="default">
                                {formatEur(tariff.fixed_monthly_eur)}/mo
                              </Text>
                            </div>
                            <div>
                              <Text as="span" variant="caption" className="block">
                                Feed-in
                              </Text>
                              <Text as="span" mono size="xs" weight="medium" tone="default">
                                €{tariff.feed_in_eur_per_kwh.toFixed(3)}/kWh
                              </Text>
                            </div>
                          </div>
                        </CardContent>
                      </Card>
                    )
                  })
                )}
              </TabsContent>

              <TabsContent value="csv-import" className="mt-4">
                <Card>
                  <CardHeader>
                    <CardTitle className="flex items-center gap-2 text-sm">
                      <FileSpreadsheet className="size-4" aria-hidden="true" />
                      Import CSV Price Strip
                    </CardTitle>
                    <CardDescription>
                      Upload a CSV file or paste rows with <code>timestamp,import_price_eur_kwh</code> (or{' '}
                      <code>price_eur_mwh</code>) to create a dynamic strip tariff.
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-4">
                    <div className="grid gap-3 sm:grid-cols-2">
                      <Field>
                        <FieldLabel htmlFor="csv-tariff-name">Tariff name</FieldLabel>
                        <Input
                          id="csv-tariff-name"
                          value={csvName}
                          onChange={(e) => setCsvName(e.target.value)}
                          placeholder="EPEX Day-Ahead NL"
                        />
                      </Field>
                      <Field>
                        <FieldLabel htmlFor="csv-tariff-country">Country</FieldLabel>
                        <Select
                          value={csvCountry}
                          onValueChange={(val) => setCsvCountry(val as TariffCountry)}
                        >
                          <SelectTrigger id="csv-tariff-country">
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="NL">Netherlands (NL)</SelectItem>
                            <SelectItem value="BE">Belgium (BE)</SelectItem>
                            <SelectItem value="SE">Sweden (SE)</SelectItem>
                          </SelectContent>
                        </Select>
                      </Field>
                    </div>

                    <div className="grid gap-3 sm:grid-cols-2">
                      <Field>
                        <FieldLabel htmlFor="csv-demand-charge">Demand charge (EUR/kW)</FieldLabel>
                        <Input
                          id="csv-demand-charge"
                          type="number"
                          step="0.1"
                          min="0"
                          value={csvDemandCharge}
                          onChange={(e) => setCsvDemandCharge(e.target.value)}
                        />
                      </Field>
                      <Field>
                        <FieldLabel htmlFor="csv-feed-in">Fallback feed-in (EUR/kWh)</FieldLabel>
                        <Input
                          id="csv-feed-in"
                          type="number"
                          step="0.01"
                          value={csvFeedIn}
                          onChange={(e) => setCsvFeedIn(e.target.value)}
                        />
                      </Field>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {filePicker.input}
                      <Button variant="outline" size="sm" type="button" onClick={filePicker.open}>
                        <Upload className="size-4" aria-hidden="true" />
                        {csvFile ? csvFile.name : 'Choose CSV file'}
                      </Button>
                      {csvFile && (
                        <Button
                          variant="ghost"
                          size="sm"
                          type="button"
                          onClick={() => setCsvFile(null)}
                        >
                          Use pasted CSV instead
                        </Button>
                      )}
                    </div>

                    {filePicker.error && (
                      <Alert variant="danger">
                        <AlertDescription>{filePicker.error}</AlertDescription>
                      </Alert>
                    )}

                    {!csvFile && (
                      <Field>
                        <div className="flex items-center justify-between">
                          <FieldLabel htmlFor="csv-raw-textarea">CSV rows</FieldLabel>
                          <Button
                            variant="ghost"
                            size="sm"
                            type="button"
                            onClick={() => setCsvContent(SAMPLE_CSV_STRIP)}
                          >
                            Load 24h sample
                          </Button>
                        </div>
                        <Textarea
                          id="csv-raw-textarea"
                          rows={7}
                          value={csvContent}
                          onChange={(e) => setCsvContent(e.target.value)}
                          className="font-mono text-xs"
                        />
                      </Field>
                    )}

                    <Button
                      className="w-full"
                      disabled={importingCsv}
                      onClick={() => void handleImportCsv()}
                    >
                      <Upload className="size-4" aria-hidden="true" />
                      {importingCsv ? 'Importing…' : 'Create Dynamic Strip Tariff'}
                    </Button>
                  </CardContent>
                </Card>
              </TabsContent>
            </Tabs>
            </CardContent>
          </Card>

          {/* Right column: Baseline vs Controlled Billing Calculator */}
          <div className="space-y-3 lg:col-span-7">
            <Card>
              <CardHeader
                action={
                  selectedTariff ? (
                    <Badge variant="neutral">
                      {selectedTariff.name} · {TARIFF_TYPE_LABELS[selectedTariff.tariff_type]}
                    </Badge>
                  ) : undefined
                }
              >
                <CardTitle className="flex items-center gap-2 text-base">
                  <Calculator className="size-4" aria-hidden="true" />
                  Baseline vs Controlled Billing Calculator
                </CardTitle>
                <CardDescription>
                  Quantify energy arbitrage and peak-shaving capacity charge savings for the
                  selected tariff profile.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                {!selectedTariff ? (
                  <EmptyState
                    variant="plain"
                    size="compact"
                    icon={<Calculator className="size-5" />}
                    title="Select or create a tariff profile"
                    description="Choose a saved tariff on the left to evaluate baseline vs peak-shaved bills."
                  />
                ) : (
                  <>
                    <div className="grid gap-3">
                      <Field>
                        <FieldLabel htmlFor="baseline-series">
                          Baseline grid import profile (kW, comma-separated)
                        </FieldLabel>
                        <Textarea
                          id="baseline-series"
                          rows={2}
                          value={baselineInput}
                          onChange={(e) => setBaselineInput(e.target.value)}
                          className="font-mono text-xs"
                        />
                      </Field>
                      <Field>
                        <FieldLabel htmlFor="controlled-series">
                          Controlled / peak-shaved import profile (kW)
                        </FieldLabel>
                        <Textarea
                          id="controlled-series"
                          rows={2}
                          value={controlledInput}
                          onChange={(e) => setControlledInput(e.target.value)}
                          className="font-mono text-xs"
                        />
                      </Field>
                      <div className="grid gap-3 sm:grid-cols-3">
                        <Field className="sm:col-span-2">
                          <FieldLabel htmlFor="export-series">
                            Optional PV export profile (kW)
                          </FieldLabel>
                          <Input
                            id="export-series"
                            value={exportInput}
                            onChange={(e) => setExportInput(e.target.value)}
                            className="font-mono text-xs"
                          />
                        </Field>
                        <Field>
                          <FieldLabel htmlFor="dt-hours">Timestep (hours)</FieldLabel>
                          <Select value={dtHours} onValueChange={setDtHours}>
                            <SelectTrigger id="dt-hours">
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              <SelectItem value="1">1.0 h (Hourly)</SelectItem>
                              <SelectItem value="0.25">0.25 h (15-min MTU)</SelectItem>
                            </SelectContent>
                          </Select>
                        </Field>
                      </div>
                    </div>

                    {compareError && (
                      <Alert variant="danger">
                        <AlertDescription>{compareError}</AlertDescription>
                      </Alert>
                    )}

                    <div className="flex flex-wrap items-center gap-2">
                      <Button disabled={comparing} onClick={() => void handleRunComparison()}>
                        <Calculator className="size-4" aria-hidden="true" />
                        {comparing ? 'Calculating…' : 'Compare Bills'}
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        type="button"
                        onClick={() => {
                          setBaselineInput(DEFAULT_BASELINE_24H)
                          setControlledInput(DEFAULT_CONTROLLED_24H)
                          setExportInput(DEFAULT_EXPORT_24H)
                        }}
                      >
                        Reset 24h peak-shave sample
                      </Button>
                    </div>
                  </>
                )}
              </CardContent>
            </Card>

            {compareResult && (
              <>
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Card className="p-4">
                    <CardStat
                      label="Baseline bill"
                      value={formatEur(compareResult.baseline.total_bill_eur)}
                      sublabel={`Peak ${compareResult.baseline.peak_import_kw.toFixed(1)} kW`}
                    />
                  </Card>
                  <Card className="p-4">
                    <CardStat
                      label="Controlled bill"
                      value={formatEur(compareResult.controlled.total_bill_eur)}
                      sublabel={`Peak ${compareResult.controlled.peak_import_kw.toFixed(1)} kW`}
                      tone="success"
                    />
                  </Card>
                  <Card className="p-4">
                    <CardStat
                      label="Capacity savings"
                      value={formatEur(compareResult.capacity_charge_savings_eur)}
                      sublabel={`-${compareResult.peak_demand_reduction_kw.toFixed(1)} kW (${compareResult.peak_demand_reduction_pct.toFixed(1)}%)`}
                      tone={compareResult.capacity_charge_savings_eur > 0 ? 'success' : 'default'}
                    />
                  </Card>
                  <Card className="p-4">
                    <CardStat
                      label="Total net savings"
                      value={formatEur(compareResult.total_savings_eur)}
                      delta={Number(compareResult.total_savings_pct.toFixed(1))}
                      tone={compareResult.total_savings_eur > 0 ? 'success' : 'default'}
                    />
                  </Card>
                </div>

                <ChartCard
                  title="Stacked Bill Breakdown"
                  description="Itemized energy, capacity/demand, fixed, tax/VAT, and feed-in credit comparison."
                  height={300}
                >
                  <EChartsBase option={chartOption} height={300} />
                </ChartCard>

                <Card>
                  <CardHeader>
                    <CardTitle className="text-sm">Itemized Bill Comparison</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Component</TableHead>
                          <TableHead className="text-right">Baseline</TableHead>
                          <TableHead className="text-right">Controlled</TableHead>
                          <TableHead className="text-right">Savings</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        <TableRow>
                          <TableCell>Energy charge</TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(compareResult.baseline.energy_cost_eur)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(compareResult.controlled.energy_cost_eur)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(compareResult.energy_cost_delta_eur)}
                          </TableCell>
                        </TableRow>
                        <TableRow>
                          <TableCell>Capacity / demand charge</TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(compareResult.baseline.capacity_peak_cost_eur)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(compareResult.controlled.capacity_peak_cost_eur)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(compareResult.capacity_charge_savings_eur)}
                          </TableCell>
                        </TableRow>
                        <TableRow>
                          <TableCell>Fixed standing fee</TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(compareResult.baseline.fixed_cost_eur)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(compareResult.controlled.fixed_cost_eur)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(
                              compareResult.baseline.fixed_cost_eur -
                                compareResult.controlled.fixed_cost_eur,
                            )}
                          </TableCell>
                        </TableRow>
                        <TableRow>
                          <TableCell>Energy tax &amp; VAT</TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(
                              compareResult.baseline.tax_levy_eur + compareResult.baseline.vat_eur,
                            )}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(
                              compareResult.controlled.tax_levy_eur +
                                compareResult.controlled.vat_eur,
                            )}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(
                              compareResult.tax_levy_savings_eur + compareResult.vat_savings_eur,
                            )}
                          </TableCell>
                        </TableRow>
                        <TableRow>
                          <TableCell>Feed-in export credit</TableCell>
                          <TableCell className="text-right font-mono">
                            -{formatEur(compareResult.baseline.export_revenue_eur)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            -{formatEur(compareResult.controlled.export_revenue_eur)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(compareResult.feed_in_delta_eur)}
                          </TableCell>
                        </TableRow>
                        <TableRow>
                          <TableCell className="font-semibold">Total bill</TableCell>
                          <TableCell className="text-right font-mono font-semibold">
                            {formatEur(compareResult.baseline.total_bill_eur)}
                          </TableCell>
                          <TableCell className="text-right font-mono font-semibold">
                            {formatEur(compareResult.controlled.total_bill_eur)}
                          </TableCell>
                          <TableCell className="text-right font-mono font-semibold text-(--success-foreground)">
                            {formatEur(compareResult.total_savings_eur)} (
                            {compareResult.total_savings_pct.toFixed(1)}%)
                          </TableCell>
                        </TableRow>
                      </TableBody>
                    </Table>
                  </CardContent>
                </Card>
              </>
            )}
          </div>
        </div>
      </div>

      {/* Create Tariff Dialog */}
      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="max-w-xl">
          <DialogHeader>
            <DialogTitle>Create Structured Tariff</DialogTitle>
            <DialogDescription>
              Configure Time-of-Use windows or an EU capacity/demand charge tariff profile.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-4">
            <Field>
              <FieldLabel htmlFor="create-tariff-name">Profile name</FieldLabel>
              <Input
                id="create-tariff-name"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder="e.g. Flanders VREG 2026 or NL Peak ToU"
              />
            </Field>

            <div className="grid gap-3 sm:grid-cols-2">
              <Field>
                <FieldLabel htmlFor="create-tariff-country">Country</FieldLabel>
                <Select
                  value={newCountry}
                  onValueChange={(val) => setNewCountry(val as TariffCountry)}
                >
                  <SelectTrigger id="create-tariff-country">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="NL">Netherlands (NL)</SelectItem>
                    <SelectItem value="BE">Belgium (BE)</SelectItem>
                    <SelectItem value="SE">Sweden (SE)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel htmlFor="create-tariff-type">Tariff structure</FieldLabel>
                <Select value={newType} onValueChange={(val) => setNewType(val as TariffType)}>
                  <SelectTrigger id="create-tariff-type">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="tou_windows">Time-of-Use Windows</SelectItem>
                    <SelectItem value="nl_kwmax">NL kWmax &amp; Saldering</SelectItem>
                    <SelectItem value="be_vreg">BE VREG Capaciteitstarief</SelectItem>
                    <SelectItem value="se_effektavgift">SE Effektavgift (Top-K)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <Field>
                <FieldLabel htmlFor="create-demand-charge" className="whitespace-nowrap">Demand (EUR/kW)</FieldLabel>
                <Input
                  id="create-demand-charge"
                  type="number"
                  step="0.5"
                  min="0"
                  value={newDemandCharge}
                  onChange={(e) => setNewDemandCharge(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="create-fixed-monthly" className="whitespace-nowrap">Fixed (EUR/mo)</FieldLabel>
                <Input
                  id="create-fixed-monthly"
                  type="number"
                  step="1"
                  min="0"
                  value={newFixedMonthly}
                  onChange={(e) => setNewFixedMonthly(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="create-feed-in" className="whitespace-nowrap">Feed-in (EUR/kWh)</FieldLabel>
                <Input
                  id="create-feed-in"
                  type="number"
                  step="0.01"
                  value={newFeedIn}
                  onChange={(e) => setNewFeedIn(e.target.value)}
                />
              </Field>
            </div>

            {newType === 'tou_windows' && (
              <div className="space-y-3 rounded-lg border border-(--border-subtle) bg-(--surface-subtle)/40 p-3.5">
                <div className="flex items-center justify-between gap-2">
                  <Text as="span" size="xs" weight="semibold" className="flex items-center gap-1.5">
                    <Clock className="size-3.5" aria-hidden="true" />
                    Time-of-Use Windows
                  </Text>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() =>
                      setNewWindows((prev) => [
                        ...prev,
                        {
                          label: `Window ${prev.length + 1}`,
                          start_hour: 9,
                          end_hour: 17,
                          rate_eur_per_kwh: 0.24,
                        },
                      ])
                    }
                  >
                    <Plus className="size-3.5" aria-hidden="true" />
                    Add window
                  </Button>
                </div>

                <Field>
                  <FieldLabel htmlFor="create-base-rate">Base rate (EUR/kWh)</FieldLabel>
                  <Input
                    id="create-base-rate"
                    type="number"
                    step="0.01"
                    value={newBaseRate}
                    onChange={(e) => setNewBaseRate(e.target.value)}
                  />
                  <FieldDescription>
                    Applied to any hour not matched by a window below.
                  </FieldDescription>
                </Field>

                <div className="space-y-2">
                  <div className="grid grid-cols-12 items-center gap-2 px-0.5 text-[11px] font-medium text-(--text-muted)">
                    <span className="col-span-5">Label</span>
                    <span className="col-span-2">Start (h)</span>
                    <span className="col-span-2">End (h)</span>
                    <span className="col-span-2">EUR/kWh</span>
                    <span className="col-span-1" aria-hidden="true" />
                  </div>
                  {newWindows.map((win, idx) => (
                    <div key={idx} className="grid grid-cols-12 items-center gap-2">
                      <div className="col-span-5">
                        <Input
                          aria-label={`Window ${idx + 1} label`}
                          value={win.label}
                          onChange={(e) =>
                            setNewWindows((prev) =>
                              prev.map((item, i) =>
                                i === idx ? { ...item, label: e.target.value } : item,
                              ),
                            )
                          }
                        />
                      </div>
                      <div className="col-span-2">
                        <Input
                          aria-label={`Window ${idx + 1} start hour`}
                          type="number"
                          min={0}
                          max={23}
                          value={win.start_hour}
                          onChange={(e) =>
                            setNewWindows((prev) =>
                              prev.map((item, i) =>
                                i === idx ? { ...item, start_hour: Number(e.target.value) } : item,
                              ),
                            )
                          }
                        />
                      </div>
                      <div className="col-span-2">
                        <Input
                          aria-label={`Window ${idx + 1} end hour`}
                          type="number"
                          min={0}
                          max={24}
                          value={win.end_hour}
                          onChange={(e) =>
                            setNewWindows((prev) =>
                              prev.map((item, i) =>
                                i === idx ? { ...item, end_hour: Number(e.target.value) } : item,
                              ),
                            )
                          }
                        />
                      </div>
                      <div className="col-span-2">
                        <Input
                          aria-label={`Window ${idx + 1} rate EUR per kWh`}
                          type="number"
                          step="0.01"
                          value={win.rate_eur_per_kwh}
                          onChange={(e) =>
                            setNewWindows((prev) =>
                              prev.map((item, i) =>
                                i === idx
                                  ? { ...item, rate_eur_per_kwh: Number(e.target.value) }
                                  : item,
                              ),
                            )
                          }
                        />
                      </div>
                      <div className="col-span-1 flex justify-end">
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          aria-label={`Remove ${win.label}`}
                          onClick={() =>
                            setNewWindows((prev) => prev.filter((_, i) => i !== idx))
                          }
                        >
                          <Trash2 className="size-3.5" aria-hidden="true" />
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {newType === 'nl_kwmax' && (
              <div className="grid gap-3 sm:grid-cols-2">
                <Field>
                  <FieldLabel htmlFor="nl-contracted-kw">Contracted kW</FieldLabel>
                  <Input
                    id="nl-contracted-kw"
                    type="number"
                    step="0.5"
                    min="0"
                    value={newContractedKw}
                    onChange={(e) => setNewContractedKw(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="nl-saldering">Saldering ratio (0–1)</FieldLabel>
                  <Input
                    id="nl-saldering"
                    type="number"
                    step="0.1"
                    min="0"
                    max="1"
                    value={newSalderingRatio}
                    onChange={(e) => setNewSalderingRatio(e.target.value)}
                  />
                </Field>
              </div>
            )}

            {newType === 'be_vreg' && (
              <Field>
                <FieldLabel htmlFor="be-min-peak">Minimum billing peak floor (kW)</FieldLabel>
                <Input
                  id="be-min-peak"
                  type="number"
                  step="0.5"
                  min="0"
                  value={newMinPeakKw}
                  onChange={(e) => setNewMinPeakKw(e.target.value)}
                />
              </Field>
            )}

            {newType === 'se_effektavgift' && (
              <div className="grid gap-3 sm:grid-cols-2">
                <Field>
                  <FieldLabel htmlFor="se-top-k">Monthly top-K peak hours</FieldLabel>
                  <Input
                    id="se-top-k"
                    type="number"
                    min="1"
                    max="10"
                    value={newTopK}
                    onChange={(e) => setNewTopK(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="se-off-peak-weight">Off-peak weight (0–1)</FieldLabel>
                  <Input
                    id="se-off-peak-weight"
                    type="number"
                    step="0.1"
                    min="0"
                    max="1"
                    value={newOffPeakWeight}
                    onChange={(e) => setNewOffPeakWeight(e.target.value)}
                  />
                </Field>
              </div>
            )}
          </DialogBody>
          <DialogFooter className="border-t border-(--border-subtle) pt-3">
            <Button variant="outline" size="sm" onClick={() => setCreateOpen(false)}>
              Cancel
            </Button>
            <Button size="sm" disabled={creating} onClick={() => void handleCreateTariff()}>
              {creating ? 'Saving…' : 'Save tariff'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </DashboardPageShell>
  )
}
