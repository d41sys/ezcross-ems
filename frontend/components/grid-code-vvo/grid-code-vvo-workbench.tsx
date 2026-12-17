'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'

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
  Field,
  FieldLabel,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
  Switch,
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
  TransformerWorkbenchIcon,
} from '@/components/ui'
import {
  buildSampleGridCodeRequest,
  buildSampleOltcVvoRequest,
  buildSampleThreePhaseRequest,
  getEnvironments,
  runGridCodeCompliance,
  runOltcVvo,
  runThreePhaseUnbalanced,
  type Environment,
  type EnvironmentHydrationMetadata,
  type GridCodeComplianceResponse,
  type OltcVvoResponse,
  type ThreePhaseUnbalancedResponse,
} from '@/lib/api'

type TabId = 'three-phase' | 'oltc-vvo' | 'grid-code'

function fmtNum(value: number | null | undefined, digits = 2, fallback = '—'): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return fallback
  return value.toFixed(digits)
}

function parseFiniteOrFallback(raw: string, fallback: number, min: number, max: number): number {
  const parsed = Number(raw)
  if (!Number.isFinite(parsed)) return fallback
  return Math.min(max, Math.max(min, parsed))
}

function HydrationBanner({ metadata }: { metadata: EnvironmentHydrationMetadata | null }) {
  if (!metadata) return null
  return (
    <Alert variant="info" className="mb-4">
      <AlertTitle>
        Hydrated from environment: {metadata.environment_name} ({metadata.country})
      </AlertTitle>
      <AlertDescription>
        LEC transformer: {metadata.lec_transformer_capacity_kw !== null ? `${fmtNum(metadata.lec_transformer_capacity_kw, 1)} kW` : 'not set'}
        {' · '}Solar PV: {fmtNum(metadata.total_solar_pv_kw, 1)} kW
        {' · '}Battery: {fmtNum(metadata.total_battery_power_kw, 1)} kW / {fmtNum(metadata.total_battery_storage_kwh, 1)} kWh
        {metadata.applied_fields.length > 0
          ? ` · Applied fields: ${metadata.applied_fields.join(', ')}`
          : ' · Explicit scenario capacities retained'}
      </AlertDescription>
    </Alert>
  )
}

export function GridCodeVvoWorkbench() {
  const { data: session, status } = useSession()
  const token = session?.user?.accessToken

  const [activeTab, setActiveTab] = useState<TabId>('three-phase')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('sample')

  const environmentId = useMemo(() => {
    if (selectedEnvId === 'sample') return undefined
    const parsed = Number(selectedEnvId)
    return Number.isInteger(parsed) && parsed > 0 ? parsed : undefined
  }, [selectedEnvId])

  // ── Tab 1: 3-Phase Unbalanced LV PF state ───────────────────────────────
  const [slackVoltagePu, setSlackVoltagePu] = useState('1.00')
  const [phaseASkewKw, setPhaseASkewKw] = useState('16.0')
  const [inverterPhaseKva, setInverterPhaseKva] = useState('12.0')
  const [pfResult, setPfResult] = useState<ThreePhaseUnbalancedResponse | null>(null)
  const [pfError, setPfError] = useState<string | null>(null)
  const [pfLoading, setPfLoading] = useState(false)

  // ── Tab 2: OLTC + Volt-Var Optimization state ───────────────────────────
  const [oltcWearEur, setOltcWearEur] = useState('0.40')
  const [oltcMaxOps, setOltcMaxOps] = useState('16')
  const [oltcEnergyPrice, setOltcEnergyPrice] = useState('0.18')
  const [oltcResult, setOltcResult] = useState<OltcVvoResponse | null>(null)
  const [oltcError, setOltcError] = useState<string | null>(null)
  const [oltcLoading, setOltcLoading] = useState(false)

  // ── Tab 3: EN 50549-1 / EN 50160 Compliance state ───────────────────────
  const [gcPriority, setGcPriority] = useState<'var' | 'watt'>('var')
  const [gcFeederROhm, setGcFeederROhm] = useState('0.22')
  const [gcAmbientTempC, setGcAmbientTempC] = useState('25.0')
  const [gcZeroExport, setGcZeroExport] = useState(false)
  const [gcResult, setGcResult] = useState<GridCodeComplianceResponse | null>(null)
  const [gcError, setGcError] = useState<string | null>(null)
  const [gcLoading, setGcLoading] = useState(false)

  // Load user's owned DB environments for optional hydration
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getEnvironments(token)
      .then((envs) => {
        if (!cancelled) setEnvironments(envs)
      })
      .catch(() => {
        // Environment list is optional; sample presets remain runnable.
      })
    return () => {
      cancelled = true
    }
  }, [token])

  const executeThreePhase = useCallback(
    async (envOverride?: number) => {
      if (!token) return
      setPfLoading(true)
      setPfError(null)
      try {
        const payload = buildSampleThreePhaseRequest({
          environmentId: envOverride ?? environmentId,
          slackVoltagePu: parseFiniteOrFallback(slackVoltagePu, 1.0, 0.9, 1.1),
          phaseASkewKw: parseFiniteOrFallback(phaseASkewKw, 16.0, 4.0, 28.0),
          inverterPhaseKva: parseFiniteOrFallback(inverterPhaseKva, 12.0, 2.0, 60.0),
        })
        const data = await runThreePhaseUnbalanced(token, payload)
        setPfResult(data)
      } catch (err) {
        setPfError(err instanceof Error ? err.message : 'Failed to solve 3-phase power flow')
      } finally {
        setPfLoading(false)
      }
    },
    [token, environmentId, slackVoltagePu, phaseASkewKw, inverterPhaseKva],
  )

  const executeOltcVvo = useCallback(
    async (envOverride?: number) => {
      if (!token) return
      setOltcLoading(true)
      setOltcError(null)
      try {
        const payload = buildSampleOltcVvoRequest({
          environmentId: envOverride ?? environmentId,
          wearCostEur: parseFiniteOrFallback(oltcWearEur, 0.4, 0.0, 25.0),
          maxTapOps: Math.round(parseFiniteOrFallback(oltcMaxOps, 16, 0, 100)),
          energyPriceEur: parseFiniteOrFallback(oltcEnergyPrice, 0.18, 0.01, 2.0),
        })
        const data = await runOltcVvo(token, payload)
        setOltcResult(data)
      } catch (err) {
        setOltcError(err instanceof Error ? err.message : 'Failed to run OLTC Volt-Var optimization')
      } finally {
        setOltcLoading(false)
      }
    },
    [token, environmentId, oltcWearEur, oltcMaxOps, oltcEnergyPrice],
  )

  const executeGridCode = useCallback(
    async (envOverride?: number) => {
      if (!token) return
      setGcLoading(true)
      setGcError(null)
      try {
        const payload = buildSampleGridCodeRequest({
          environmentId: envOverride ?? environmentId,
          priority: gcPriority,
          feederROhm: parseFiniteOrFallback(gcFeederROhm, 0.22, 0.01, 1.0),
          ambientTempC: parseFiniteOrFallback(gcAmbientTempC, 25.0, -20.0, 55.0),
          zeroExport: gcZeroExport,
        })
        const data = await runGridCodeCompliance(token, payload)
        setGcResult(data)
      } catch (err) {
        setGcError(err instanceof Error ? err.message : 'Failed to evaluate grid-code compliance')
      } finally {
        setGcLoading(false)
      }
    },
    [token, environmentId, gcPriority, gcFeederROhm, gcAmbientTempC, gcZeroExport],
  )

  // StrictMode-safe initial auto-load per tab guarded on committed React state
  useEffect(() => {
    if (!token || activeTab !== 'three-phase' || pfResult !== null || pfError !== null) return
    let cancelled = false
    void runThreePhaseUnbalanced(token, buildSampleThreePhaseRequest({ environmentId }))
      .then((data) => {
        if (!cancelled) setPfResult(data)
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setPfError(err instanceof Error ? err.message : 'Failed to solve 3-phase power flow')
        }
      })
    return () => {
      cancelled = true
    }
  }, [token, activeTab, pfResult, pfError, environmentId])

  useEffect(() => {
    if (!token || activeTab !== 'oltc-vvo' || oltcResult !== null || oltcError !== null) return
    let cancelled = false
    void runOltcVvo(token, buildSampleOltcVvoRequest({ environmentId }))
      .then((data) => {
        if (!cancelled) setOltcResult(data)
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setOltcError(err instanceof Error ? err.message : 'Failed to run OLTC VVO')
        }
      })
    return () => {
      cancelled = true
    }
  }, [token, activeTab, oltcResult, oltcError, environmentId])

  useEffect(() => {
    if (!token || activeTab !== 'grid-code' || gcResult !== null || gcError !== null) return
    let cancelled = false
    void runGridCodeCompliance(token, buildSampleGridCodeRequest({ environmentId }))
      .then((data) => {
        if (!cancelled) setGcResult(data)
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setGcError(err instanceof Error ? err.message : 'Failed to run grid-code compliance')
        }
      })
    return () => {
      cancelled = true
    }
  }, [token, activeTab, gcResult, gcError, environmentId])

  const pfBusy = pfLoading || (Boolean(token) && activeTab === 'three-phase' && pfResult === null && pfError === null)
  const oltcBusy = oltcLoading || (Boolean(token) && activeTab === 'oltc-vvo' && oltcResult === null && oltcError === null)
  const gcBusy = gcLoading || (Boolean(token) && activeTab === 'grid-code' && gcResult === null && gcError === null)

  // ── ECharts Option 1: 3-Phase Bus Voltages (Baseline vs Balanced) ───────
  const threePhaseChartOption = useMemo<EChartsOption>(() => {
    const baseBuses = pfResult?.baseline?.buses ?? {}
    const balBuses = pfResult?.balanced?.buses ?? {}
    const busKeys = Object.keys(baseBuses).sort((a, b) => Number(a) - Number(b))
    const labels = busKeys.map((id) => `Bus ${id}`)

    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { top: 0 },
      grid: { left: 52, right: 24, top: 56, bottom: 32 },
      xAxis: { type: 'category', data: labels },
      yAxis: {
        type: 'value',
        name: 'Voltage (pu)',
        min: 0.88,
        max: 1.12,
      },
      series: [
        {
          name: 'Base Va',
          type: 'bar',
          data: busKeys.map((k) => Number((baseBuses[k]?.v_a_pu ?? 1).toFixed(4))),
          markLine: {
            silent: true,
            symbol: 'none',
            data: [
              { yAxis: 0.9, name: 'EN 50160 Min' },
              { yAxis: 1.1, name: 'EN 50160 Max' },
            ],
          },
        },
        {
          name: 'Base Vb',
          type: 'bar',
          data: busKeys.map((k) => Number((baseBuses[k]?.v_b_pu ?? 1).toFixed(4))),
        },
        {
          name: 'Base Vc',
          type: 'bar',
          data: busKeys.map((k) => Number((baseBuses[k]?.v_c_pu ?? 1).toFixed(4))),
        },
        {
          name: 'Balanced Va',
          type: 'line',
          smooth: false,
          data: busKeys.map((k) => Number((balBuses[k]?.v_a_pu ?? 1).toFixed(4))),
        },
        {
          name: 'Balanced Vb',
          type: 'line',
          smooth: false,
          data: busKeys.map((k) => Number((balBuses[k]?.v_b_pu ?? 1).toFixed(4))),
        },
        {
          name: 'Balanced Vc',
          type: 'line',
          smooth: false,
          data: busKeys.map((k) => Number((balBuses[k]?.v_c_pu ?? 1).toFixed(4))),
        },
      ],
    }
  }, [pfResult])

  // ── ECharts Option 2: OLTC Tap Schedule & Voltage Envelope ──────────────
  const oltcChartOption = useMemo<EChartsOption>(() => {
    const ts = oltcResult?.timeseries ?? []
    const hours = ts.map((row) => `H${row.step}`)

    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0 },
      grid: { left: 56, right: 56, top: 56, bottom: 32 },
      xAxis: { type: 'category', data: hours },
      yAxis: [
        { type: 'value', name: 'Voltage (pu)', min: 0.9, max: 1.1 },
        { type: 'value', name: 'OLTC Tap', min: -6, max: 6, interval: 2 },
      ],
      series: [
        {
          name: 'Min Bus Voltage (pu)',
          type: 'line',
          yAxisIndex: 0,
          data: ts.map((r) => Number(r.min_voltage_pu.toFixed(4))),
          markLine: {
            silent: true,
            symbol: 'none',
            data: [
              { yAxis: 0.95, name: 'Vmin 0.95' },
              { yAxis: 1.05, name: 'Vmax 1.05' },
            ],
          },
        },
        {
          name: 'Max Bus Voltage (pu)',
          type: 'line',
          yAxisIndex: 0,
          data: ts.map((r) => Number(r.max_voltage_pu.toFixed(4))),
        },
        {
          name: 'OLTC Tap Step',
          type: 'bar',
          step: 'end',
          yAxisIndex: 1,
          data: ts.map((r) => r.tap_position),
        },
      ],
    }
  }, [oltcResult])

  // ── ECharts Option 3: Controlled vs Uncontrolled Feeder Voltage & Curtailment
  const gridCodeChartOption = useMemo<EChartsOption>(() => {
    const unctrlV = gcResult?.uncontrolled_feeder?.voltages_pu ?? []
    const ctrlV = gcResult?.controlled_feeder?.voltages_pu ?? []
    const curt = gcResult?.curtailed_kw ?? []
    const steps = unctrlV.map((_, idx) => `T${idx + 1}`)

    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0 },
      grid: { left: 56, right: 56, top: 56, bottom: 32 },
      xAxis: { type: 'category', data: steps },
      yAxis: [
        { type: 'value', name: 'Feeder Voltage (pu)', min: 0.92, max: 1.18 },
        { type: 'value', name: 'Curtailed (kW)', min: 0 },
      ],
      series: [
        {
          name: 'Uncontrolled V (pu)',
          type: 'line',
          yAxisIndex: 0,
          lineStyle: { type: 'dashed' },
          data: unctrlV.map((v) => Number(v.toFixed(4))),
          markLine: {
            silent: true,
            symbol: 'none',
            data: [{ yAxis: 1.1, name: 'EN 50160 Max (1.10 pu)' }],
          },
        },
        {
          name: 'Controlled V (pu)',
          type: 'line',
          yAxisIndex: 0,
          data: ctrlV.map((v) => Number(v.toFixed(4))),
        },
        {
          name: 'Curtailed DER (kW)',
          type: 'bar',
          yAxisIndex: 1,
          data: curt.map((c) => Number(c.toFixed(2))),
        },
      ],
    }
  }, [gcResult])

  if (status === 'loading') {
    return (
      <DashboardPageShell>
        <div className="flex min-h-[40vh] items-center justify-center gap-2">
          <Spinner size="md" />
          <Text tone="soft">Loading Grid Code &amp; VVO session…</Text>
        </div>
      </DashboardPageShell>
    )
  }

  return (
    <DashboardPageShell>
      <div className="flex flex-col gap-3">
        <PageHeader
          eyebrow="LV Distribution & Grid Codes"
          title="Grid Code & VVO Workbench"
          description="Evaluate 4-wire unbalanced LV hosting and active phase balancing, discrete OLTC Volt-Var optimization, and EN 50549-1 / EU 2016/631 / EN 50160 / IEC 60076-7 compliance."
          icon={<TransformerWorkbenchIcon aria-hidden="true" />}
          badge={<Badge variant="info">Sample scenario (labelled)</Badge>}
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
                <SelectTrigger className="w-60" aria-label="Environment hydration source">
                  <SelectValue placeholder="Sample feeder only" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="sample">Sample scenario (labelled)</SelectItem>
                  {environments.map((env) => (
                    <SelectItem key={env.id} value={String(env.id)}>
                      Hydrate: {env.name} ({env.country})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          }
        />

        <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as TabId)}>
          <TabsList>
            <TabsTrigger value="three-phase">3-Phase Unbalanced PF</TabsTrigger>
            <TabsTrigger value="oltc-vvo">OLTC + Volt-Var Optimization</TabsTrigger>
            <TabsTrigger value="grid-code">EN 50549-1 / EN 50160 Compliance</TabsTrigger>
          </TabsList>

          {/* ── TAB 1: THREE-PHASE UNBALANCED LV PF ─────────────────────── */}
          <TabsContent value="three-phase" className="mt-4 flex flex-col gap-4">
            <Card>
              <CardHeader
                action={
                  <Badge variant="neutral">Sample scenario (labelled): 400 V 4-wire Dutch LV feeder</Badge>
                }
              >
                <CardTitle>Active Phase Balancing Parameters</CardTitle>
                <CardDescription>
                  4-bus radial 400 V feeder with positive/zero-sequence cable impedances (Ohm/km) and single-phase EV/PV skew on phase A.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Field>
                    <FieldLabel htmlFor="pf-slack-v">Slack Voltage (pu)</FieldLabel>
                    <Input
                      id="pf-slack-v"
                      type="number"
                      step="0.01"
                      value={slackVoltagePu}
                      onChange={(e) => setSlackVoltagePu(e.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="pf-skew">Bus 2 Phase-A Load (kW)</FieldLabel>
                    <Input
                      id="pf-skew"
                      type="number"
                      step="1"
                      value={phaseASkewKw}
                      onChange={(e) => setPhaseASkewKw(e.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="pf-inv-kva">Balancer Rating / Phase (kVA)</FieldLabel>
                    <Input
                      id="pf-inv-kva"
                      type="number"
                      step="1"
                      value={inverterPhaseKva}
                      onChange={(e) => setInverterPhaseKva(e.target.value)}
                    />
                  </Field>
                  <div className="flex items-end">
                    <Button
                      type="button"
                      onClick={() => void executeThreePhase()}
                      disabled={pfBusy || !token}
                      className="w-full"
                    >
                      {pfBusy ? 'Solving BFS…' : 'Run 3-Phase Balancing'}
                    </Button>
                  </div>
                </div>
              </CardContent>
            </Card>

            {pfError && (
              <Alert variant="danger">
                <AlertTitle>3-Phase solver error</AlertTitle>
                <AlertDescription>{pfError}</AlertDescription>
              </Alert>
            )}

            <HydrationBanner metadata={pfResult?.hydrated_from_environment ?? null} />

            {pfResult && (
              <>
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Card>
                    <CardStat
                      label="Max VUF (Balanced vs Base)"
                      value={`${fmtNum(pfResult.comparison?.balanced_max_vuf_pct, 2)}%`}
                      sublabel={`Base ${fmtNum(pfResult.comparison?.baseline_max_vuf_pct, 2)}% · −${fmtNum(pfResult.comparison?.max_vuf_reduction_pct, 2)} pp`}
                      tone={pfResult.comparison?.balanced_en_50160_compliant ? 'success' : 'warning'}
                    />
                  </Card>
                  <Card>
                    <CardStat
                      label="Peak Neutral Current"
                      value={`${fmtNum(pfResult.comparison?.balanced_max_neutral_current_a, 1)} A`}
                      sublabel={`Base ${fmtNum(pfResult.comparison?.baseline_max_neutral_current_a, 1)} A · −${fmtNum(pfResult.comparison?.max_neutral_current_reduction_a, 1)} A`}
                      tone="blue"
                    />
                  </Card>
                  <Card>
                    <CardStat
                      label="Feeder Losses"
                      value={`${fmtNum(pfResult.comparison?.balanced_loss_p_kw, 3)} kW`}
                      sublabel={`Saved ${fmtNum(pfResult.comparison?.feeder_loss_reduction_kw, 3)} kW (${fmtNum(pfResult.comparison?.feeder_loss_relative_reduction_pct, 1)}%)`}
                      tone="success"
                    />
                  </Card>
                  <Card>
                    <CardStat
                      label="EN 50160 Compliance"
                      value={pfResult.comparison?.balanced_en_50160_compliant ? 'Compliant' : 'Violation'}
                      sublabel={
                        pfResult.comparison?.en_50160_compliance_rescued
                          ? 'Rescued from baseline VUF breach'
                          : pfResult.comparison?.baseline_en_50160_compliant
                            ? 'Baseline already compliant'
                            : 'Further inverter capacity needed'
                      }
                      tone={pfResult.comparison?.balanced_en_50160_compliant ? 'success' : 'danger'}
                    />
                  </Card>
                </div>

                <Card>
                  <CardHeader>
                    <CardTitle>Per-Bus Phase Voltage Profile (Baseline vs Balanced)</CardTitle>
                    <CardDescription>
                      Bars show unbalanced baseline phase voltages (Va/Vb/Vc); lines show phase-balanced post-dispatch voltages against EN 50160 ±10% limits.
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    <EChartsBase option={threePhaseChartOption} height={320} loading={pfBusy} />
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <CardTitle>Branch Phase &amp; Neutral Ampacity Loading (Balanced)</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Branch</TableHead>
                          <TableHead>From → To</TableHead>
                          <TableHead>Max Phase (A)</TableHead>
                          <TableHead>Neutral In (A)</TableHead>
                          <TableHead>Neutral Load (%)</TableHead>
                          <TableHead>Loss (kW)</TableHead>
                          <TableHead>Status</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {(pfResult.balanced?.branches ?? []).map((br) => (
                          <TableRow key={br.branch_id}>
                            <TableCell>{br.branch_id}</TableCell>
                            <TableCell>
                              Bus {br.from_bus} → Bus {br.to_bus}
                            </TableCell>
                            <TableCell>{fmtNum(br.max_phase_current_a, 1)}</TableCell>
                            <TableCell>{fmtNum(br.i_n_mag_a, 1)}</TableCell>
                            <TableCell>{fmtNum(br.neutral_loading_pct, 1)}%</TableCell>
                            <TableCell>{fmtNum(br.p_loss_kw, 3)}</TableCell>
                            <TableCell>
                              <Badge
                                variant={br.phase_overloaded || br.neutral_overloaded ? 'danger' : 'success'}
                                size="sm"
                              >
                                {br.phase_overloaded || br.neutral_overloaded ? 'Overloaded' : 'Within rating'}
                              </Badge>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </CardContent>
                </Card>
              </>
            )}
          </TabsContent>

          {/* ── TAB 2: OLTC + VOLT-VAR OPTIMIZATION ─────────────────────── */}
          <TabsContent value="oltc-vvo" className="mt-4 flex flex-col gap-4">
            <Card>
              <CardHeader
                action={
                  <Badge variant="neutral">Sample scenario (labelled): 24h ZIP + IEEE 1547 LV feeder</Badge>
                }
              >
                <CardTitle>Discrete OLTC Dynamic Programming Settings</CardTitle>
                <CardDescription>
                  Optimizes discrete transformer tap steps jointly with ZIP CVR loads and IEEE 1547-2018 Volt-Var / Volt-Watt inverter equilibrium.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Field>
                    <FieldLabel htmlFor="oltc-wear">Tap Wear Cost (EUR/step)</FieldLabel>
                    <Input
                      id="oltc-wear"
                      type="number"
                      step="0.1"
                      value={oltcWearEur}
                      onChange={(e) => setOltcWearEur(e.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="oltc-max-ops">Max Daily Tap Operations</FieldLabel>
                    <Input
                      id="oltc-max-ops"
                      type="number"
                      step="1"
                      value={oltcMaxOps}
                      onChange={(e) => setOltcMaxOps(e.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="oltc-price">Energy Price (EUR/kWh)</FieldLabel>
                    <Input
                      id="oltc-price"
                      type="number"
                      step="0.01"
                      value={oltcEnergyPrice}
                      onChange={(e) => setOltcEnergyPrice(e.target.value)}
                    />
                  </Field>
                  <div className="flex items-end">
                    <Button
                      type="button"
                      onClick={() => void executeOltcVvo()}
                      disabled={oltcBusy || !token}
                      className="w-full"
                    >
                      {oltcBusy ? 'Optimizing DP…' : 'Run OLTC VVO'}
                    </Button>
                  </div>
                </div>
              </CardContent>
            </Card>

            {oltcError && (
              <Alert variant="danger">
                <AlertTitle>OLTC VVO error</AlertTitle>
                <AlertDescription>{oltcError}</AlertDescription>
              </Alert>
            )}

            <HydrationBanner metadata={oltcResult?.hydrated_from_environment ?? null} />

            {oltcResult && (
              <>
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Card>
                    <CardStat
                      label="Optimized Total Cost"
                      value={`€${fmtNum(oltcResult.optimized.total_cost_eur, 2)}`}
                      sublabel={`Saves €${fmtNum(oltcResult.comparison.cost_savings_eur, 2)} vs fixed-tap · €${fmtNum(oltcResult.comparison.passive_cost_savings_eur, 2)} vs passive`}
                      tone="success"
                    />
                  </Card>
                  <Card>
                    <CardStat
                      label="Total Tap Operations"
                      value={`${oltcResult.total_tap_operations}`}
                      sublabel={`Wear cost €${fmtNum(oltcResult.optimized.tap_wear_cost_eur, 2)}`}
                      tone="blue"
                    />
                  </Card>
                  <Card>
                    <CardStat
                      label="Voltage Envelope"
                      value={`${fmtNum(oltcResult.optimized.min_voltage_pu, 3)} – ${fmtNum(oltcResult.optimized.max_voltage_pu, 3)} pu`}
                      sublabel={`EN 50160 violations: ${oltcResult.optimized.en50160_violation_steps} steps`}
                      tone={oltcResult.optimized.en50160_violation_steps === 0 ? 'success' : 'warning'}
                    />
                  </Card>
                  <Card>
                    <CardStat
                      label="CVR Load & Loss Savings"
                      value={`${fmtNum(oltcResult.comparison.cvr_savings_vs_baseline_kwh, 1)} kWh`}
                      sublabel={`Feeder load ${fmtNum(oltcResult.optimized.total_load_kwh, 0)} kWh · Loss Δ ${fmtNum(oltcResult.comparison.loss_reduction_kwh, 2)} kWh`}
                      tone="blue"
                    />
                  </Card>
                </div>

                <Card>
                  <CardHeader>
                    <CardTitle>24-Hour OLTC Tap Trajectory &amp; Feeder Voltage Envelope</CardTitle>
                    <CardDescription>
                      Min/max bus voltages across the 4-bus feeder alongside optimal discrete tap steps (left axis: pu; right axis: tap index).
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    <EChartsBase option={oltcChartOption} height={320} loading={oltcBusy} />
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <CardTitle>Control Strategy Benchmark Comparison</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Strategy</TableHead>
                          <TableHead>Total Cost (EUR)</TableHead>
                          <TableHead>Feeder Loss (kWh)</TableHead>
                          <TableHead>Voltage Violation (pu·h)</TableHead>
                          <TableHead>Curtailment (kWh)</TableHead>
                          <TableHead>Min / Max V (pu)</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {[
                          { label: 'Optimized OLTC + Volt-Var', row: oltcResult.optimized },
                          { label: 'Fixed Tap + Volt-Var Baseline', row: oltcResult.baseline },
                          { label: 'Fixed Tap Passive Unity-PF', row: oltcResult.passive_baseline },
                        ].map(({ label, row }) => (
                          <TableRow key={label}>
                            <TableCell>{label}</TableCell>
                            <TableCell>€{fmtNum(row.total_cost_eur, 2)}</TableCell>
                            <TableCell>{fmtNum(row.total_loss_kwh, 2)}</TableCell>
                            <TableCell>{fmtNum(row.total_voltage_violation_pu_h, 4)}</TableCell>
                            <TableCell>{fmtNum(row.total_curtailed_kwh, 2)}</TableCell>
                            <TableCell>
                              {fmtNum(row.min_voltage_pu, 3)} / {fmtNum(row.max_voltage_pu, 3)}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </CardContent>
                </Card>
              </>
            )}
          </TabsContent>

          {/* ── TAB 3: EN 50549-1 / EN 50160 / IEC 60076-7 COMPLIANCE ───── */}
          <TabsContent value="grid-code" className="mt-4 flex flex-col gap-4">
            <Card>
              <CardHeader
                action={
                  <Badge variant="neutral">Sample scenario (labelled): LFSM-O + Volt-Var/Watt + IEC 60076-7</Badge>
                }
              >
                <CardTitle>Grid-Code Compliance &amp; Zero-Export Parameters</CardTitle>
                <CardDescription>
                  Tests EN 50549-1 Q(U)/P(U), EU 2016/631 over-frequency droop (50.35 / 50.45 Hz event), IEC 60076-7 transformer hot-spot aging, and optional zero-export limits.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
                  <Field>
                    <FieldLabel htmlFor="gc-priority">Capability Priority</FieldLabel>
                    <Select
                      value={gcPriority}
                      onValueChange={(v) => setGcPriority(v as 'var' | 'watt')}
                    >
                      <SelectTrigger id="gc-priority">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="var">Var Priority (Q first)</SelectItem>
                        <SelectItem value="watt">Watt Priority (P first)</SelectItem>
                      </SelectContent>
                    </Select>
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="gc-r-ohm">Feeder Resistance R (Ohm)</FieldLabel>
                    <Input
                      id="gc-r-ohm"
                      type="number"
                      step="0.02"
                      value={gcFeederROhm}
                      onChange={(e) => setGcFeederROhm(e.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="gc-temp">Ambient Temp (°C)</FieldLabel>
                    <Input
                      id="gc-temp"
                      type="number"
                      step="1"
                      value={gcAmbientTempC}
                      onChange={(e) => setGcAmbientTempC(e.target.value)}
                    />
                  </Field>
                  <div className="flex flex-col justify-end gap-2 pb-1">
                    <div className="flex items-center gap-2">
                      <Switch
                        id="gc-zero-export"
                        checked={gcZeroExport}
                        onCheckedChange={setGcZeroExport}
                      />
                      <FieldLabel htmlFor="gc-zero-export">Zero-Export Limit (0 kW)</FieldLabel>
                    </div>
                  </div>
                  <div className="flex items-end">
                    <Button
                      type="button"
                      onClick={() => void executeGridCode()}
                      disabled={gcBusy || !token}
                      className="w-full"
                    >
                      {gcBusy ? 'Auditing…' : 'Run Compliance Audit'}
                    </Button>
                  </div>
                </div>
              </CardContent>
            </Card>

            {gcError && (
              <Alert variant="danger">
                <AlertTitle>Grid-code compliance error</AlertTitle>
                <AlertDescription>{gcError}</AlertDescription>
              </Alert>
            )}

            <HydrationBanner metadata={gcResult?.hydrated_from_environment ?? null} />

            {gcResult && (
              <>
                <Alert
                  variant={
                    gcResult.verdict === 'PASS'
                      ? 'success'
                      : gcResult.verdict === 'WARN'
                        ? 'warning'
                        : 'danger'
                  }
                >
                  <AlertTitle>Compliance Verdict: {gcResult.verdict}</AlertTitle>
                  <AlertDescription>
                    {gcResult.reasons.length > 0
                      ? gcResult.reasons.join(' · ')
                      : 'All EN 50160 voltage, feeder thermal, export-limit, and IEC 60076-7 transformer checks passed.'}
                  </AlertDescription>
                </Alert>

                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Card>
                    <CardStat
                      label="EN 50160 In-Band"
                      value={`${fmtNum(gcResult.en50160_compliance_pct, 1)}%`}
                      sublabel={`Peak V ${fmtNum(gcResult.controlled_peak_voltage_pu, 3)} pu (uncontrolled ${fmtNum(gcResult.uncontrolled_peak_voltage_pu, 3)} pu)`}
                      tone={gcResult.controlled_feeder.en50160_compliant ? 'success' : 'danger'}
                    />
                  </Card>
                  <Card>
                    <CardStat
                      label="Peak Voltage Reduction"
                      value={`−${fmtNum(gcResult.peak_voltage_reduction_pu, 4)} pu`}
                      sublabel={`Static hosting: ${fmtNum(gcResult.controlled_feeder.hosting_capacity_kw, 1)} kW (${gcResult.controlled_feeder.hosting_capacity_binding})`}
                      tone="blue"
                    />
                  </Card>
                  <Card>
                    <CardStat
                      label="Curtailed Energy"
                      value={`${fmtNum(gcResult.total_curtailed_energy_kwh, 2)} kWh`}
                      sublabel={`LFSM-O droop ${fmtNum(gcResult.droop_curtailed_energy_kwh, 2)} · Volt-Watt ${fmtNum(gcResult.volt_watt_curtailed_energy_kwh, 2)}`}
                      tone="warning"
                    />
                  </Card>
                  <Card>
                    <CardStat
                      label="Transformer Hot-Spot"
                      value={`${fmtNum(gcResult.peak_hot_spot_temp_c, 1)} °C`}
                      sublabel={`Aging ${fmtNum(gcResult.transformer.equivalent_aging_factor, 2)}x · Export breaches: ${gcResult.export_limit_violations}`}
                      tone={gcResult.transformer.overload_detected ? 'danger' : 'success'}
                    />
                  </Card>
                </div>

                <Card>
                  <CardHeader>
                    <CardTitle>Controlled vs Uncontrolled Feeder Voltage &amp; Curtailment</CardTitle>
                    <CardDescription>
                      Compares uncontrolled PV overvoltage (dashed) against EN 50549-1 Q(U)/P(U) + EU 2016/631 LFSM-O controlled voltage and active-power curtailment.
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    <EChartsBase option={gridCodeChartOption} height={320} loading={gcBusy} />
                  </CardContent>
                </Card>
              </>
            )}
          </TabsContent>
        </Tabs>
      </div>
    </DashboardPageShell>
  )
}
