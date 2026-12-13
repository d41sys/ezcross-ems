import { afterEach, describe, expect, it, vi } from 'vitest'

import { WIRE_PROTO } from '@/lib/agent/generated/ezc-wire.js'
import {
  approvePlan,
  cancelRun,
  createConversation,
  createPlan,
  deleteConversation,
  getConversation,
  getConversationHistory,
  listConversations,
  openAgentSocket,
  sendMessage,
  updateConversation,
} from '@/lib/api/agent'
import {
  compareAlgorithms,
  getAlgorithmComparison,
  getAlgorithmRecommendation,
  type AlgorithmComparisonResponse,
  type AlgorithmRecommendation,
} from '@/lib/api/algorithm-comparison'
import { ApiError } from '@/lib/api/core'
import {
  deleteDataset,
  downloadDataset,
  getDataset,
  getDatasetPreview,
  getDatasets,
  uploadDataset,
  type Dataset,
  type DatasetPreview,
} from '@/lib/api/datasets'
import {
  getExplanationArtifact,
  getExplanationBlock,
  listExplanations,
  triggerExplanation,
} from '@/lib/api/experiment-explanations'
import {
  generateCounterfactual,
  getShapExplanation,
  getShapSummary,
  getSimulationHourExplanation,
  listCounterfactuals,
  type CounterfactualResponse,
  type HourlyExplanationData,
  type ShapExplanation,
  type ShapSummaryResponse,
} from '@/lib/api/explanations'
import type {
  AgentConversation,
  AgentPlan,
  ConversationHistoryResponse,
  PlanApprovalResponse,
  RunCancelResponse,
  SendMessageResponse,
} from '@/types/agent'
import type { ExplanationArtifact, ExplanationBlock } from '@/types/explanation-artifact'

function makeJsonResponse(body: unknown, status = 200, statusText = 'OK'): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    statusText,
    headers: status === 204 ? undefined : { 'Content-Type': 'application/json' },
  })
}

function stubFetchWith(response: Response): ReturnType<typeof vi.fn> {
  const mockFetch = vi.fn().mockResolvedValue(response)
  vi.stubGlobal('fetch', mockFetch)
  return mockFetch
}

function getCall(mockFetch: ReturnType<typeof vi.fn>, index = 0): {
  url: string
  init: RequestInit
  headers: Record<string, string>
} {
  const call = mockFetch.mock.calls[index]
  expect(call).toBeDefined()
  const [url, init] = call as [string, RequestInit]
  return {
    url,
    init,
    headers: (init.headers ?? {}) as Record<string, string>,
  }
}

class FakeWebSocket {
  static OPEN = 1
  static instances: FakeWebSocket[] = []
  readyState = FakeWebSocket.OPEN
  sent: string[] = []
  private readonly listeners = new Map<string, Set<(ev?: unknown) => void>>()

  constructor(public readonly url: string) {
    FakeWebSocket.instances.push(this)
    queueMicrotask(() => this.emit('open'))
  }

  addEventListener(type: string, fn: (ev?: unknown) => void): void {
    const existing = this.listeners.get(type) ?? new Set()
    existing.add(fn)
    this.listeners.set(type, existing)
  }

  removeEventListener(type: string, fn: (ev?: unknown) => void): void {
    this.listeners.get(type)?.delete(fn)
  }

  send(data: string): void {
    this.sent.push(data)
  }

  close(): void {}

  emit(type: string): void {
    for (const fn of this.listeners.get(type) ?? []) fn({})
  }
}

describe('datasets.ts API client', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  const sampleDataset: Dataset = {
    id: 14,
    name: 'Campus Demand 2025',
    description: 'Hourly metered demand',
    file_type: 'CSV',
    category: 'DEMAND',
    file_size_bytes: 102400,
    row_count: 8760,
    metadata_: {
      columns: ['timestamp', 'load_kw'],
      first_date: '2025-01-01',
      last_date: '2025-12-31',
      resolution_minutes: 60,
    },
    tags: ['campus'],
    uploaded_by: 1,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
  }

  it('getDatasets, getDataset, and getDatasetPreview build expected paths and query params', async () => {
    const listMock = stubFetchWith(makeJsonResponse([sampleDataset]))
    expect(await getDatasets('tok-ds')).toEqual([sampleDataset])
    expect(getCall(listMock).url).toBe('/api/v1/datasets')
    expect(getCall(listMock).headers.Authorization).toBe('Bearer tok-ds')

    const singleMock = stubFetchWith(makeJsonResponse(sampleDataset))
    expect(await getDataset(14, 'tok-ds')).toEqual(sampleDataset)
    expect(getCall(singleMock).url).toBe('/api/v1/datasets/14')

    const preview: DatasetPreview = {
      id: 14,
      name: 'Campus Demand 2025',
      columns: ['timestamp', 'load_kw'],
      rows: [{ timestamp: '2025-01-01T00:00:00Z', load_kw: '120' }],
      total_rows: 8760,
    }
    const defaultPreviewMock = stubFetchWith(makeJsonResponse(preview))
    expect(await getDatasetPreview(14, 'tok-ds')).toEqual(preview)
    expect(getCall(defaultPreviewMock).url).toBe('/api/v1/datasets/14/preview?rows=100')

    const customPreviewMock = stubFetchWith(makeJsonResponse(preview))
    await getDatasetPreview(14, 'tok-ds', 25)
    expect(getCall(customPreviewMock).url).toBe('/api/v1/datasets/14/preview?rows=25')
  })

  it('uploadDataset submits FormData without Content-Type and reports progress milestones', async () => {
    const mockFetch = stubFetchWith(makeJsonResponse(sampleDataset, 201))
    const file = new File(['timestamp,load_kw\n2025-01-01T00:00:00Z,10\n'], 'demand.csv', {
      type: 'text/csv',
    })
    const progressEvents: number[] = []

    const result = await uploadDataset(
      file,
      { name: 'Campus Demand 2025', description: 'Hourly metered demand', category: 'DEMAND' },
      'tok-up',
      (pct) => progressEvents.push(pct),
    )

    expect(result).toEqual(sampleDataset)
    expect(progressEvents).toEqual([10, 100])
    const { url, init, headers } = getCall(mockFetch)
    expect(url).toBe('/api/v1/datasets')
    expect(init.method).toBe('POST')
    expect(headers.Authorization).toBe('Bearer tok-up')
    expect(headers['Content-Type']).toBeUndefined()
    expect(init.body).toBeInstanceOf(FormData)
    const fd = init.body as FormData
    expect(fd.get('file')).toBe(file)
    expect(fd.get('name')).toBe('Campus Demand 2025')
    expect(fd.get('description')).toBe('Hourly metered demand')
    expect(fd.get('category')).toBe('DEMAND')
    expect(fd.get('tags')).toBe('[]')
  })

  it('uploadDataset defaults category to OTHER, omits description when absent, and stops progress on error', async () => {
    const okMock = stubFetchWith(makeJsonResponse(sampleDataset, 201))
    const file = new File(['a,b\n1,2\n'], 'other.csv', { type: 'text/csv' })
    await uploadDataset(file, { name: 'Other Series' }, 'tok-up')
    const fd = getCall(okMock).init.body as FormData
    expect(fd.get('category')).toBe('OTHER')
    expect(fd.get('description')).toBeNull()

    stubFetchWith(makeJsonResponse({ detail: 'Invalid CSV' }, 422, 'Unprocessable Entity'))
    const progressEvents: number[] = []
    await expect(
      uploadDataset(file, { name: 'Broken' }, 'tok-up', (pct) => progressEvents.push(pct)),
    ).rejects.toBeInstanceOf(ApiError)
    expect(progressEvents).toEqual([10])
  })

  it('deleteDataset DELETEs /api/v1/datasets/:id and downloadDataset fetches Blob via apiFetchBlob', async () => {
    const delMock = stubFetchWith(makeJsonResponse(null, 204))
    await deleteDataset(14, 'tok-ds')
    expect(getCall(delMock).url).toBe('/api/v1/datasets/14')
    expect(getCall(delMock).init.method).toBe('DELETE')

    const csvText = 'timestamp,load_kw\n2025-01-01T00:00:00Z,10\n'
    const blobMock = stubFetchWith(
      new Response(csvText, { status: 200, headers: { 'Content-Type': 'text/csv' } }),
    )
    const blob = await downloadDataset(14, 'tok-ds')
    expect(Object.prototype.toString.call(blob)).toBe('[object Blob]')
    expect(await blob.text()).toBe(csvText)
    expect(blob.size).toBe(csvText.length)
    expect(blob.type).toContain('text/csv')
    const dlCall = getCall(blobMock)
    expect(dlCall.url).toBe('/api/v1/datasets/14/download')
    expect(dlCall.headers.Authorization).toBe('Bearer tok-ds')
    expect(dlCall.headers['Content-Type']).toBeUndefined()

    stubFetchWith(makeJsonResponse({ detail: 'Dataset missing' }, 404, 'Not Found'))
    await expect(downloadDataset(999, 'tok-ds')).rejects.toSatisfy((err: unknown) => {
      expect(err).toBeInstanceOf(ApiError)
      expect((err as ApiError).status).toBe(404)
      expect((err as ApiError).message).toBe('Dataset missing')
      return true
    })
  })
})

describe('algorithm-comparison.ts API client', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  const sampleComparison: AlgorithmComparisonResponse = {
    simulation_id: 8,
    algorithms: [
      {
        name: 'milp',
        status: 'optimal',
        solve_time_s: 1.4,
        cost_eur: 120.5,
        grid_import_kwh: 310,
        grid_export_kwh: 40,
        self_consumption_pct: 78,
        self_sufficiency_pct: 61,
        peak_import_kw: 45,
        violations: 0,
        rank: 1,
        error: null,
        metadata: { hourly_cost_eur: [5.1, 4.9] },
      },
    ],
    problem_summary: {
      horizon_hours: 24,
      num_assets: 4,
      grid_limit_kw: 100,
    },
  }

  it('compareAlgorithms POSTs algorithm request to /api/v1/simulations/:id/compare', async () => {
    const mockFetch = stubFetchWith(makeJsonResponse(sampleComparison))

    const res = await compareAlgorithms('tok-cmp', 8, {
      algorithms: ['milp', 'sac'],
      timeout_seconds: 60,
    })

    expect(res).toEqual(sampleComparison)
    const { url, init, headers } = getCall(mockFetch)
    expect(url).toBe('/api/v1/simulations/8/compare')
    expect(init.method).toBe('POST')
    expect(headers.Authorization).toBe('Bearer tok-cmp')
    expect(JSON.parse(init.body as string)).toEqual({
      algorithms: ['milp', 'sac'],
      timeout_seconds: 60,
    })
  })

  it('getAlgorithmComparison GETs cached comparison with no-store cache', async () => {
    const mockFetch = stubFetchWith(makeJsonResponse(sampleComparison))

    const res = await getAlgorithmComparison('tok-cmp', 8)

    expect(res).toEqual(sampleComparison)
    const { url, init, headers } = getCall(mockFetch)
    expect(url).toBe('/api/v1/simulations/8/compare')
    expect(init.method).toBe('GET')
    expect(init.cache).toBe('no-store')
    expect(headers.Authorization).toBe('Bearer tok-cmp')
  })

  it('getAlgorithmRecommendation encodes optimization_goal and supports optional token', async () => {
    const rec: AlgorithmRecommendation = {
      algorithm: 'milp',
      confidence: 0.92,
      rationale: 'Best cost under grid constraints',
      simulation_id: 8,
    }
    const defaultMock = stubFetchWith(makeJsonResponse(rec))
    expect(await getAlgorithmRecommendation(8)).toEqual(rec)
    expect(getCall(defaultMock).url).toBe(
      '/api/v1/simulations/8/recommendation?optimization_goal=balanced',
    )
    expect(getCall(defaultMock).headers.Authorization).toBeUndefined()

    const encodedMock = stubFetchWith(makeJsonResponse(rec))
    await getAlgorithmRecommendation(8, 'peak shaving & cost', 'tok-rec')
    expect(getCall(encodedMock).url).toBe(
      '/api/v1/simulations/8/recommendation?optimization_goal=peak%20shaving%20%26%20cost',
    )
    expect(getCall(encodedMock).headers.Authorization).toBe('Bearer tok-rec')
  })
})

describe('explanations.ts API client', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('getSimulationHourExplanation GETs hourly explanation with encoded level and optional token', async () => {
    const hourly: HourlyExplanationData = {
      hour: 14,
      explanation: 'Battery charged during low solar tariff.',
      template_used: 'charge_solar',
      confidence: 0.91,
      level: 'detailed',
      state_snapshot: {
        price: 0.08,
        soc: 64,
        action: 'charge',
        grid_import: 0,
        grid_export: 12.4,
      },
    }
    const defaultMock = stubFetchWith(makeJsonResponse(hourly))
    expect(await getSimulationHourExplanation(12, 14)).toEqual(hourly)
    expect(getCall(defaultMock).url).toBe('/api/v1/simulations/12/explain/14?level=simple')
    expect(getCall(defaultMock).headers.Authorization).toBeUndefined()

    const detailedMock = stubFetchWith(makeJsonResponse(hourly))
    await getSimulationHourExplanation(12, 14, 'detailed', 'tok-xai')
    expect(getCall(detailedMock).url).toBe('/api/v1/simulations/12/explain/14?level=detailed')
    expect(getCall(detailedMock).headers.Authorization).toBe('Bearer tok-xai')
  })

  it('getShapExplanation handles optional query params and omits empty hours arrays', async () => {
    const shap: ShapExplanation = {
      id: 1,
      simulation_id: 12,
      algorithm: 'milp',
      state_hash: 'hash-1',
      feature_importance: { price: 0.65, soc: 0.35 },
      top_features: ['price', 'soc'],
      computation_time_s: 0.8,
      shap_method: 'kernel',
      created_at: '2026-01-01T00:00:00Z',
      expires_at: null,
    }

    const bareMock = stubFetchWith(makeJsonResponse(shap))
    expect(await getShapExplanation(12, 'tok-xai')).toEqual(shap)
    expect(getCall(bareMock).url).toBe('/api/v1/simulations/12/explanations')

    const emptyHoursMock = stubFetchWith(makeJsonResponse(shap))
    await getShapExplanation(12, 'tok-xai', { force_recompute: false, hours: [] })
    expect(getCall(emptyHoursMock).url).toBe('/api/v1/simulations/12/explanations')

    const fullMock = stubFetchWith(makeJsonResponse(shap))
    await getShapExplanation(12, 'tok-xai', { force_recompute: true, hours: [0, 12, 23] })
    expect(getCall(fullMock).url).toBe(
      '/api/v1/simulations/12/explanations?force_recompute=true&hours=0%2C12%2C23',
    )
  })

  it('getShapSummary, generateCounterfactual, and listCounterfactuals hit expected endpoints', async () => {
    const summary: ShapSummaryResponse = {
      simulation_id: 12,
      algorithm: 'milp',
      feature_summary: [{ feature_name: 'price', mean_importance: 0.55, std_importance: 0.1, rank: 1 }],
      num_hours_explained: 24,
      total_computation_time_s: 2.1,
      created_at: '2026-01-01T00:00:00Z',
    }
    const sumMock = stubFetchWith(makeJsonResponse(summary))
    expect(await getShapSummary(12, 'tok-xai')).toEqual(summary)
    expect(getCall(sumMock).url).toBe('/api/v1/simulations/12/explanations/summary')

    const cf: CounterfactualResponse = {
      id: 5,
      simulation_id: 12,
      original_params: { battery_capacity_kwh: 100 },
      counterfactual_params: { battery_capacity_kwh: 200 },
      original_cost: 150,
      counterfactual_cost: 128,
      cost_delta: -22,
      cost_delta_pct: -14.67,
      kpi_deltas: { grid_import_kwh: -45, grid_export_kwh: -10, self_sufficiency_pct: 8.5 },
      created_at: '2026-01-01T00:00:00Z',
    }
    const genMock = stubFetchWith(makeJsonResponse(cf, 201))
    const req = { parameter: 'battery_capacity_kwh', value: 200, ev_load_profile: [0, 7.4] }
    expect(await generateCounterfactual(12, req, 'tok-xai')).toEqual(cf)
    expect(getCall(genMock).url).toBe('/api/v1/simulations/12/counterfactuals')
    expect(getCall(genMock).init.method).toBe('POST')
    expect(JSON.parse(getCall(genMock).init.body as string)).toEqual(req)

    const listMock = stubFetchWith(makeJsonResponse([cf]))
    expect(await listCounterfactuals(12, 'tok-xai')).toEqual([cf])
    expect(getCall(listMock).url).toBe('/api/v1/simulations/12/counterfactuals')
  })
})

describe('experiment-explanations.ts API client', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  const sampleArtifact: ExplanationArtifact = {
    id: 71,
    experiment_id: 19,
    workspace_id: 3,
    version: 2,
    workload: 'optimisation',
    target: 'cost_eur',
    scope: 'site',
    provider: 'shap',
    method_version: '1.0',
    status: 'ready',
    quality_summary: { fidelity: { value: 0.96, direction: 'higher_is_better' } },
    error: null,
    created_at: '2026-01-01T00:00:00Z',
  }

  const sampleBlock: ExplanationBlock = {
    id: 301,
    artifact_id: 71,
    block_id: 'summary/kpi?v=1#top',
    kind: 'summary',
    method: 'shap',
    target: 'cost_eur',
    units: 'EUR',
    scope: 'site',
    inline_payload: { headline: 'Tariff arbitrage drove savings' },
    payload_ref: null,
    quality: null,
    provenance: { source: 'worker' },
  }

  it('triggerExplanation POSTs with default force=false and explicit force=true without duplicating /api/v1', async () => {
    const defaultMock = stubFetchWith(
      makeJsonResponse({ artifact_id: 71, status: 'queued', version: 2 }, 202),
    )
    const res = await triggerExplanation(19, 'tok-exp')
    expect(res).toEqual({ artifact_id: 71, status: 'queued', version: 2 })
    expect(getCall(defaultMock).url).toBe('/api/v1/experiments/19/explanations')
    expect(getCall(defaultMock).init.method).toBe('POST')
    expect(JSON.parse(getCall(defaultMock).init.body as string)).toEqual({ force: false })

    const forceMock = stubFetchWith(
      makeJsonResponse({ artifact_id: 72, status: 'queued', version: 3 }, 202),
    )
    await triggerExplanation(19, 'tok-exp', true)
    expect(JSON.parse(getCall(forceMock).init.body as string)).toEqual({ force: true })
  })

  it('listExplanations and getExplanationArtifact GET expected endpoints', async () => {
    const listMock = stubFetchWith(makeJsonResponse([sampleArtifact]))
    expect(await listExplanations(19, 'tok-exp')).toEqual([sampleArtifact])
    expect(getCall(listMock).url).toBe('/api/v1/experiments/19/explanations')
    expect(getCall(listMock).headers.Authorization).toBe('Bearer tok-exp')

    const artMock = stubFetchWith(makeJsonResponse(sampleArtifact))
    expect(await getExplanationArtifact(71, 'tok-exp')).toEqual(sampleArtifact)
    expect(getCall(artMock).url).toBe('/api/v1/explanation-artifacts/71')
  })

  it('getExplanationBlock URL-encodes blockId path segments containing reserved characters', async () => {
    const normalMock = stubFetchWith(makeJsonResponse(sampleBlock))
    expect(await getExplanationBlock(71, 'driver_summary', 'tok-exp')).toEqual(sampleBlock)
    expect(getCall(normalMock).url).toBe('/api/v1/explanation-artifacts/71/blocks/driver_summary')

    const encodedMock = stubFetchWith(makeJsonResponse(sampleBlock))
    await getExplanationBlock(71, 'summary/kpi?v=1#top', 'tok-exp')
    expect(getCall(encodedMock).url).toBe(
      '/api/v1/explanation-artifacts/71/blocks/summary%2Fkpi%3Fv%3D1%23top',
    )
  })
})

describe('agent.ts API client', () => {
  afterEach(() => {
    FakeWebSocket.instances = []
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  const sampleConversation: AgentConversation = {
    id: 50,
    workspace_id: 3,
    owner_id: 1,
    title: 'Peak shaving study',
    state: 'collecting',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
  }

  const samplePlan: AgentPlan = {
    id: 80,
    conversation_id: 50,
    version: 2,
    content_hash: 'sha256-plan-v2',
    payload: { steps: ['forecast', 'optimise'] },
    state: 'proposed',
    approved_by: null,
    approved_at: null,
    created_at: '2026-01-02T00:00:00Z',
  }

  it('handles conversation CRUD and includeArchived filter', async () => {
    const createNoTitleMock = stubFetchWith(makeJsonResponse(sampleConversation, 201))
    expect(await createConversation('tok-ag')).toEqual(sampleConversation)
    expect(getCall(createNoTitleMock).url).toBe('/api/v1/agent/conversations')
    expect(getCall(createNoTitleMock).init.method).toBe('POST')
    expect(getCall(createNoTitleMock).init.body).toBeUndefined()

    const createTitleMock = stubFetchWith(makeJsonResponse(sampleConversation, 201))
    await createConversation('tok-ag', 'Peak shaving study')
    expect(JSON.parse(getCall(createTitleMock).init.body as string)).toEqual({
      title: 'Peak shaving study',
    })

    const getMock = stubFetchWith(makeJsonResponse(sampleConversation))
    expect(await getConversation(50, 'tok-ag')).toEqual(sampleConversation)
    expect(getCall(getMock).url).toBe('/api/v1/agent/conversations/50')

    const listDefaultMock = stubFetchWith(makeJsonResponse([sampleConversation]))
    expect(await listConversations('tok-ag')).toEqual([sampleConversation])
    expect(getCall(listDefaultMock).url).toBe('/api/v1/agent/conversations')

    const listArchivedMock = stubFetchWith(makeJsonResponse([sampleConversation]))
    await listConversations('tok-ag', { includeArchived: true })
    expect(getCall(listArchivedMock).url).toBe('/api/v1/agent/conversations?include_archived=true')

    const updateMock = stubFetchWith(makeJsonResponse({ ...sampleConversation, state: 'archived' }))
    await updateConversation(50, { archived: true, title: 'Archived study' }, 'tok-ag')
    expect(getCall(updateMock).url).toBe('/api/v1/agent/conversations/50')
    expect(getCall(updateMock).init.method).toBe('PATCH')
    expect(JSON.parse(getCall(updateMock).init.body as string)).toEqual({
      archived: true,
      title: 'Archived study',
    })

    const deleteMock = stubFetchWith(makeJsonResponse(null, 204))
    await deleteConversation(50, 'tok-ag')
    expect(getCall(deleteMock).url).toBe('/api/v1/agent/conversations/50')
    expect(getCall(deleteMock).init.method).toBe('DELETE')
  })

  it('handles conversation history, messaging, planning, approval, and run cancellation', async () => {
    const history: ConversationHistoryResponse = {
      messages: [],
      cards: [],
      plan: samplePlan,
      run: null,
    }
    const histMock = stubFetchWith(makeJsonResponse(history))
    expect(await getConversationHistory(50, 'tok-ag')).toEqual(history)
    expect(getCall(histMock).url).toBe('/api/v1/agent/conversations/50/messages')

    const msgRes: SendMessageResponse = {
      messages: [],
      cards: [],
      questions: ['Which horizon?'],
      plan: null,
    }
    const sendMock = stubFetchWith(makeJsonResponse(msgRes, 201))
    expect(await sendMessage(50, 'Reduce peak demand by 15%', 'tok-ag')).toEqual(msgRes)
    expect(getCall(sendMock).url).toBe('/api/v1/agent/conversations/50/messages')
    expect(getCall(sendMock).init.method).toBe('POST')
    expect(JSON.parse(getCall(sendMock).init.body as string)).toEqual({
      content: 'Reduce peak demand by 15%',
    })

    const planMock = stubFetchWith(makeJsonResponse(samplePlan, 201))
    expect(await createPlan(50, 'tok-ag')).toEqual(samplePlan)
    expect(getCall(planMock).url).toBe('/api/v1/agent/conversations/50/plans')
    expect(getCall(planMock).init.method).toBe('POST')

    const approvalRes: PlanApprovalResponse = {
      plan: { ...samplePlan, state: 'approved' },
      run: {
        id: 90,
        plan_id: 80,
        status: 'queued',
        idempotency_key: 'idem-1',
        created_at: '2026-01-02T00:01:00Z',
      },
      conversation: { ...sampleConversation, state: 'running' },
    }
    const approveMock = stubFetchWith(makeJsonResponse(approvalRes))
    expect(await approvePlan(50, samplePlan, 'tok-ag')).toEqual(approvalRes)
    expect(getCall(approveMock).url).toBe('/api/v1/agent/conversations/50/plans/80/approve')
    expect(getCall(approveMock).init.method).toBe('POST')
    expect(JSON.parse(getCall(approveMock).init.body as string)).toEqual({
      plan_version: 2,
      plan_hash: 'sha256-plan-v2',
    })

    const cancelRes: RunCancelResponse = {
      run: {
        id: 90,
        plan_id: 80,
        status: 'cancelled',
        idempotency_key: 'idem-1',
        cancellation_requested_at: '2026-01-02T00:02:00Z',
        created_at: '2026-01-02T00:01:00Z',
      },
      conversation: { ...sampleConversation, state: 'cancelled' },
    }
    const cancelMock = stubFetchWith(makeJsonResponse(cancelRes, 202))
    expect(await cancelRun(50, 90, 'tok-ag')).toEqual(cancelRes)
    expect(getCall(cancelMock).url).toBe('/api/v1/agent/conversations/50/runs/90/cancel')
    expect(getCall(cancelMock).init.method).toBe('POST')
  })

  it('openAgentSocket fetches a ws-ticket, omits name when unset, and propagates ticket ApiError', async () => {
    const ticketMock = stubFetchWith(makeJsonResponse({ ticket: 'tkt_abc', expires_in: 30 }, 201))
    const ws = (await openAgentSocket({
      token: 'tok-ws',
      serverUrl: 'ws://127.0.0.1:9999',
      WebSocketImpl: FakeWebSocket as unknown as typeof WebSocket,
    })) as unknown as FakeWebSocket

    expect(getCall(ticketMock).url).toBe('/api/v1/agent/ws-ticket')
    expect(getCall(ticketMock).init.method).toBe('POST')
    expect(ws.url).toBe('ws://127.0.0.1:9999')
    expect(JSON.parse(ws.sent[0])).toEqual({
      t: 'hello',
      proto: WIRE_PROTO,
      ticket: 'tkt_abc',
    })

    FakeWebSocket.instances = []
    stubFetchWith(makeJsonResponse({ detail: 'Unauthorized' }, 401, 'Unauthorized'))
    await expect(
      openAgentSocket({
        token: 'bad-tok',
        serverUrl: 'ws://127.0.0.1:9999',
        WebSocketImpl: FakeWebSocket as unknown as typeof WebSocket,
      }),
    ).rejects.toSatisfy((err: unknown) => {
      expect(err).toBeInstanceOf(ApiError)
      expect((err as ApiError).status).toBe(401)
      return true
    })
    expect(FakeWebSocket.instances).toHaveLength(0)
  })
})
