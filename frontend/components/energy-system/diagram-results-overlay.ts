import type { Building } from '@/lib/api'
import type { SimulationRowRunEntry } from '@/lib/simulation-runs'
import type { EnergyFlowEdge, EnergyFlowNode, PlannerLiveSnapshot } from './flow-types'
import type {
  DiagramEdgeFlowInput,
  DiagramNodeMetricInput,
  DiagramRunKpis,
  EdgeFlowDirection,
  EdgeResultOverlay,
  NodeResultOverlay,
  ResultStatusTone,
  SchematicRunResults,
} from './types'

export type {
  DiagramEdgeFlowInput,
  DiagramNodeMetricInput,
  DiagramRunKpis,
  EdgeFlowDirection,
  EdgeResultOverlay,
  NodeResultOverlay,
  ResultStatusTone,
  SchematicRunResults,
}

export interface OverlayNodeLike {
  id: string
  type?: string
  data: Record<string, unknown>
}

export interface OverlayEdgeLike {
  id: string
  source: string
  target: string
  animated?: boolean
  data?: Record<string, unknown>
}

export interface MappedDiagramResults<
  TNode extends OverlayNodeLike = EnergyFlowNode,
  TEdge extends OverlayEdgeLike = EnergyFlowEdge,
> {
  nodes: TNode[]
  edges: TEdge[]
  hasResults: boolean
  summary: {
    mappedNodeCount: number
    mappedEdgeCount: number
  }
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function maxFinite(values: readonly number[] | undefined): number | null {
  if (!values || values.length === 0) return null
  let max = -Infinity
  let found = false
  for (let i = 0; i < values.length; i += 1) {
    const v = values[i]
    if (Number.isFinite(v)) {
      if (!found || v > max) {
        max = v
        found = true
      }
    }
  }
  return found ? max : null
}

function maxAbsFinite(values: readonly number[] | undefined): number | null {
  if (!values || values.length === 0) return null
  let max = 0
  let found = false
  for (let i = 0; i < values.length; i += 1) {
    const v = Math.abs(values[i])
    if (Number.isFinite(v)) {
      if (!found || v > max) {
        max = v
        found = true
      }
    }
  }
  return found ? max : null
}

function sumPositiveFinite(values: readonly number[] | undefined): number | null {
  if (!values || values.length === 0) return null
  let sum = 0
  let found = false
  for (let i = 0; i < values.length; i += 1) {
    const v = values[i]
    if (Number.isFinite(v)) {
      sum += Math.max(0, v)
      found = true
    }
  }
  return found ? sum : null
}

function formatPowerKw(kw: number): string {
  const abs = Math.abs(kw)
  if (abs >= 1000) {
    return `${(kw / 1000).toFixed(2)} MW`
  }
  return `${kw.toFixed(1)} kW`
}

function formatEnergyKwh(kwh: number): string {
  const abs = Math.abs(kwh)
  if (abs >= 1000) {
    return `${(kwh / 1000).toFixed(1)} MWh`
  }
  return `${Math.round(kwh)} kWh`
}

function formatDeltaPct(deltaPct: number): string {
  const sign = deltaPct > 0 ? '+' : ''
  return `${sign}${deltaPct.toFixed(1)}% vs base`
}

function deriveFallbackNodeMetric(
  node: OverlayNodeLike,
  kpis: DiagramRunKpis | null | undefined,
): DiagramNodeMetricInput | null {
  if (!kpis) return null
  const kind = node.type ?? (typeof node.data.kind === 'string' ? node.data.kind : '')

  switch (kind) {
    case 'pvNode':
      if (!isFiniteNumber(kpis.pvGenerationKw)) return null
      return { powerKw: kpis.pvGenerationKw }
    case 'bessNode':
      if (!isFiniteNumber(kpis.batterySocPct)) return null
      return { socPct: kpis.batterySocPct }
    case 'gridNode':
      if (!isFiniteNumber(kpis.peakImportKw) && !isFiniteNumber(kpis.gridImportKwh)) return null
      return {
        powerKw: kpis.peakImportKw ?? null,
        energyKwh: kpis.gridImportKwh ?? null,
        baselineDeltaPct: kpis.baselinePeakDeltaPct ?? null,
      }
    case 'buildingNode':
    case 'electricityDemandNode':
      if (
        !isFiniteNumber(kpis.buildingDemandKw) &&
        !isFiniteNumber(kpis.selfConsumptionPct) &&
        !isFiniteNumber(kpis.selfSufficiencyPct)
      ) {
        return null
      }
      return {
        powerKw: kpis.buildingDemandKw ?? null,
        selfConsumptionPct: kpis.selfConsumptionPct ?? null,
        selfSufficiencyPct: kpis.selfSufficiencyPct ?? null,
        baselineDeltaPct: kpis.baselineCostDeltaPct ?? null,
      }
    default:
      return null
  }
}

function buildNodeOverlay(
  node: OverlayNodeLike,
  metric: DiagramNodeMetricInput,
): NodeResultOverlay | null {
  const parts: string[] = []

  if (metric.label && metric.label.trim().length > 0) {
    parts.push(metric.label.trim())
  }
  if (isFiniteNumber(metric.powerKw)) {
    parts.push(formatPowerKw(metric.powerKw))
  }
  if (isFiniteNumber(metric.socPct)) {
    parts.push(`SoC ${Math.round(metric.socPct)}%`)
  }
  if (isFiniteNumber(metric.selfConsumptionPct)) {
    parts.push(`SC ${Math.round(metric.selfConsumptionPct)}%`)
  } else if (isFiniteNumber(metric.selfSufficiencyPct)) {
    parts.push(`SS ${Math.round(metric.selfSufficiencyPct)}%`)
  }
  if (isFiniteNumber(metric.energyKwh)) {
    parts.push(formatEnergyKwh(metric.energyKwh))
  }

  if (parts.length === 0) {
    return null
  }

  const primaryLabel = parts[0]
  const secondaryLabel = parts[1]
  const deltaLabel = isFiniteNumber(metric.baselineDeltaPct)
    ? formatDeltaPct(metric.baselineDeltaPct)
    : undefined

  const kind = node.type ?? (typeof node.data.kind === 'string' ? node.data.kind : '')
  let tone: ResultStatusTone = 'neutral'

  if (isFiniteNumber(metric.socPct)) {
    tone = metric.socPct <= 20 ? 'warning' : 'info'
  } else if (isFiniteNumber(metric.baselineDeltaPct)) {
    // Lower grid peak/cost vs baseline is favourable for grid & buildings; higher generation/SC is favourable.
    const lowerIsBetter = kind === 'gridNode' || kind === 'buildingNode' || kind === 'electricityDemandNode'
    const favorable = lowerIsBetter ? metric.baselineDeltaPct < 0 : metric.baselineDeltaPct > 0
    if (metric.baselineDeltaPct === 0) {
      tone = 'neutral'
    } else {
      tone = favorable ? 'success' : 'warning'
    }
  } else if (isFiniteNumber(metric.selfConsumptionPct)) {
    tone = metric.selfConsumptionPct >= 60 ? 'success' : 'info'
  } else if (kind === 'pvNode') {
    tone = 'success'
  }

  return {
    primaryLabel,
    ...(secondaryLabel ? { secondaryLabel } : {}),
    ...(deltaLabel ? { deltaLabel } : {}),
    socPct: isFiniteNumber(metric.socPct) ? metric.socPct : null,
    tone,
    metrics: { ...metric },
  }
}

function buildEdgeOverlay(
  edge: OverlayEdgeLike,
  flow: DiagramEdgeFlowInput,
): EdgeResultOverlay {
  const maxCapacityKw =
    edge.data && isFiniteNumber(edge.data.max_capacity_kw) && edge.data.max_capacity_kw > 0
      ? edge.data.max_capacity_kw
      : null

  const utilizationPct = isFiniteNumber(flow.utilizationPct)
    ? Math.max(0, Math.round(flow.utilizationPct))
    : maxCapacityKw
      ? Math.max(0, Math.round((Math.abs(flow.flowKw) / maxCapacityKw) * 100))
      : null

  const direction: EdgeFlowDirection =
    flow.direction ??
    (Math.abs(flow.flowKw) < 0.05 ? 'idle' : flow.flowKw < 0 ? 'reverse' : 'forward')

  let tone: ResultStatusTone = 'success'
  if (utilizationPct !== null && utilizationPct >= 90) {
    tone = 'danger'
  } else if (utilizationPct !== null && utilizationPct >= 75) {
    tone = 'warning'
  } else if (direction === 'idle') {
    tone = 'neutral'
  }

  return {
    flowKw: flow.flowKw,
    formattedFlow: formatPowerKw(Math.abs(flow.flowKw)),
    utilizationPct,
    ...(utilizationPct !== null ? { formattedUtilization: `${utilizationPct}%` } : {}),
    direction,
    tone,
  }
}

/**
 * Pure mapper attaching typed simulation/run overlay metrics onto schematic nodes and edges
 * without mutating the underlying site model or input arrays.
 */
export function mapRunResultsToDiagram<
  TNode extends OverlayNodeLike = EnergyFlowNode,
  TEdge extends OverlayEdgeLike = EnergyFlowEdge,
>(
  nodes: readonly TNode[],
  edges: readonly TEdge[],
  results: SchematicRunResults | null | undefined,
): MappedDiagramResults<TNode, TEdge> {
  if (!results) {
    return {
      nodes: nodes.map((node) => {
        if (!('resultOverlay' in node.data)) {
          return { ...node, data: { ...node.data } }
        }
        const nextData = { ...node.data }
        delete nextData.resultOverlay
        return { ...node, data: nextData }
      }),
      edges: edges.map((edge) => {
        const currentData = edge.data ?? {}
        if (!('resultOverlay' in currentData)) {
          return { ...edge, data: { ...currentData } }
        }
        const nextData = { ...currentData }
        delete nextData.resultOverlay
        return { ...edge, data: nextData }
      }),
      hasResults: false,
      summary: { mappedNodeCount: 0, mappedEdgeCount: 0 },
    }
  }

  let mappedNodeCount = 0
  let mappedEdgeCount = 0

  const nextNodes = nodes.map((node) => {
    const explicitMetric = results.nodeMetrics?.[node.id]
    const metric = explicitMetric ?? deriveFallbackNodeMetric(node, results.kpis)
    const overlay = metric ? buildNodeOverlay(node, metric) : null

    if (overlay) {
      mappedNodeCount += 1
      return {
        ...node,
        data: {
          ...node.data,
          resultOverlay: overlay,
        },
      }
    }

    const nextData = { ...node.data }
    delete nextData.resultOverlay
    return { ...node, data: nextData }
  })

  const nextEdges = edges.map((edge) => {
    const pairKey = `${edge.source}->${edge.target}`
    const flow = results.edgeFlows?.[edge.id] ?? results.edgeFlows?.[pairKey]
    const currentData = edge.data ?? {}

    if (flow && isFiniteNumber(flow.flowKw)) {
      mappedEdgeCount += 1
      const overlay = buildEdgeOverlay(edge, flow)
      return {
        ...edge,
        animated: overlay.direction !== 'idle' ? true : Boolean(edge.animated),
        data: {
          ...currentData,
          resultOverlay: overlay,
        },
      }
    }

    const nextData = { ...currentData }
    delete nextData.resultOverlay
    return { ...edge, data: nextData }
  })

  return {
    nodes: nextNodes,
    edges: nextEdges,
    hasResults: mappedNodeCount > 0 || mappedEdgeCount > 0,
    summary: { mappedNodeCount, mappedEdgeCount },
  }
}

/**
 * Checks whether a SchematicRunResults payload contains any displayable metrics or flows.
 */
export function hasSchematicRunResults(results: SchematicRunResults | null | undefined): boolean {
  if (!results) return false
  if (results.nodeMetrics && Object.keys(results.nodeMetrics).length > 0) return true
  if (results.edgeFlows && Object.keys(results.edgeFlows).length > 0) return true
  if (results.kpis) {
    return Object.values(results.kpis).some((value) => isFiniteNumber(value))
  }
  return false
}

/**
 * Converts the environment page's latest completed run and live snapshot into
 * a `SchematicRunResults` payload for the diagram results overlay.
 */
export function buildSchematicRunResultsFromRun(
  latestRun: SimulationRowRunEntry | null | undefined,
  liveSnapshot: PlannerLiveSnapshot | null | undefined,
  buildings: readonly Building[] = [],
): SchematicRunResults | null {
  const hasRun = latestRun != null && latestRun.status === 'COMPLETED'
  const hasLive = liveSnapshot?.hasCompletedRun === true
  if (!hasRun && !hasLive) {
    return null
  }

  const pvPeak = maxFinite(latestRun?.series?.pv) ?? liveSnapshot?.pvGenerationKw ?? null
  const demandPeak = maxFinite(latestRun?.series?.demand) ?? liveSnapshot?.buildingDemandKw ?? null
  const importSeries = latestRun?.series?.grid_import ?? []
  const exportSeries = latestRun?.series?.grid_export ?? []
  const gridSeriesLength = Math.max(importSeries.length, exportSeries.length)
  const netGridSeries = Array.from(
    { length: gridSeriesLength },
    (_, idx) => (importSeries[idx] ?? 0) - (exportSeries[idx] ?? 0),
  )
  const gridPeak = maxAbsFinite(netGridSeries)
  const gridImportKwh = sumPositiveFinite(importSeries)
  const lastNetGrid = netGridSeries.length > 0 ? netGridSeries.at(-1) : null
  const latestGridKw = isFiniteNumber(lastNetGrid) ? lastNetGrid : null
  const socPct =
    latestRun?.series?.soc?.length
      ? Number(((latestRun.series.soc.at(-1) ?? 0) * 100).toFixed(1))
      : (liveSnapshot?.batterySocPct ?? null)

  const selfConsumptionPct = latestRun?.kpis?.SC != null ? Number((latestRun.kpis.SC * (latestRun.kpis.SC <= 1 ? 100 : 1)).toFixed(1)) : null
  const selfSufficiencyPct = latestRun?.kpis?.SS != null ? Number((latestRun.kpis.SS * (latestRun.kpis.SS <= 1 ? 100 : 1)).toFixed(1)) : null

  const nodeMetrics: Record<string, DiagramNodeMetricInput> = {}
  const edgeFlows: Record<string, DiagramEdgeFlowInput> = {}

  if (isFiniteNumber(gridPeak)) {
    nodeMetrics.gridSource = {
      powerKw: gridPeak,
      ...(gridImportKwh != null ? { energyKwh: gridImportKwh } : {}),
    }
    edgeFlows['e-gridSource-mvBus'] = {
      flowKw: latestGridKw ?? gridPeak,
      direction: latestGridKw != null && latestGridKw < 0 ? 'reverse' : 'forward',
    }
  }

  if (buildings.length > 0 && isFiniteNumber(demandPeak)) {
    const perBuildingKw = demandPeak / buildings.length
    for (const building of buildings) {
      nodeMetrics[`building-${building.id}`] = {
        powerKw: Number(perBuildingKw.toFixed(1)),
        selfConsumptionPct,
        selfSufficiencyPct,
      }
      if (building.connected_to_network) {
        edgeFlows[`e-tap-bldg-${building.id}`] = {
          flowKw: Number(perBuildingKw.toFixed(1)),
          direction: 'forward',
        }
      }
    }
  }

  return {
    runId: latestRun?.runId,
    label: latestRun?.algorithm ?? 'Latest run',
    kpis: {
      selfConsumptionPct,
      selfSufficiencyPct,
      peakImportKw: gridPeak,
      gridImportKwh,
      pvGenerationKw: pvPeak,
      batterySocPct: socPct,
      buildingDemandKw: demandPeak,
    },
    nodeMetrics,
    edgeFlows,
  }
}
