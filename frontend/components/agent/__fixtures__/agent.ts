import type {
  AgentConversation,
  AgentEvent,
  AgentMessage,
  AgentPlan,
  AgentRun,
  InputCard,
  PlanApprovalResponse,
  SendMessageResponse,
} from '@/types/agent'
import type { InputFieldOptions } from '../structured-input-cards'

export const conversation: AgentConversation = {
  id: 318,
  workspace_id: 4,
  owner_id: 1,
  title: 'Amsterdam-Noord LEC — peak shaving study',
  state: 'planning',
  created_at: '2026-09-22T08:14:00Z',
  updated_at: '2026-09-22T08:19:30Z',
}

function msg(id: number, role: AgentMessage['role'], content: string, minute: number, message_type = 'text'): AgentMessage {
  return {
    id,
    conversation_id: conversation.id,
    role,
    message_type,
    content,
    entity_refs: [],
    citations: [],
    created_at: `2026-09-22T08:${String(14 + minute).padStart(2, '0')}:00Z`,
  }
}

export const messageWithReasoning: AgentMessage = {
  ...msg(
    2,
    'assistant',
    'I found the environment "Amsterdam-Noord LEC" with 450 kWp rooftop PV, a 1 MWh community BESS and 14 heat pumps behind a 630 kW grid connection. I will use the July 2026 day-ahead prices (avg € 84.20/MWh).',
    1,
  ),
  reasoning_summary:
    'Identified 4 assets from environment graph, parsed tariff schedule for July 2026, and validated 630 kW connection ceiling.',
  reasoning_duration_s: 12,
}

export const messages: AgentMessage[] = [
  msg(1, 'user', 'Compare MILP and rule-based dispatch for the Amsterdam-Noord LEC over July, minimising grid peak.', 0),
  messageWithReasoning,
  msg(3, 'user', 'Also include the heat pump flexibility.', 3),
  msg(4, 'assistant', 'Done — heat pumps are now flexible with a ±1.5 °C comfort band. The plan is ready for review.', 4),
]

export const errorMessage: AgentMessage = msg(
  5,
  'assistant',
  'Optimization failed: HiGHS solver encountered infeasibility with the current comfort band constraint. Please widen the band or reduce peak shaving target.',
  5,
  'error',
)

export const cards: InputCard[] = [
  { field: 'environment_id', value: 12, label: 'Amsterdam-Noord LEC', status: 'confirmed' },
  { field: 'service', value: 'optimisation', status: 'confirmed' },
  { field: 'algorithm_ids', value: ['milp_highs', 'rule_based_soc'], status: 'proposed' },
  { field: 'kpi_ids', value: ['peak_import_kw', 'self_consumption_pct'], status: 'proposed' },
  { field: 'grid_limit_kw', value: 630, status: 'proposed' },
  { field: 'price_signal', value: null, status: 'unavailable', error: 'No intraday prices for NL in July' },
  { field: 'comfort_band_c', value: '4', label: '±4 °C', status: 'invalid', error: 'Must be ≤ 2 °C' },
]

/** Allowed values for the option fields above (what the drawer loads from the registries). */
export const fieldOptions: InputFieldOptions = {
  environment_id: [
    { value: '12', label: 'Amsterdam-Noord LEC' },
    { value: '15', label: 'Uppsala Solby' },
  ],
  algorithm_ids: [
    { value: 'milp_highs', label: 'MILP (HiGHS)' },
    { value: 'rule_based_soc', label: 'Rule-based SoC' },
    { value: 'mpc', label: 'Model predictive control' },
  ],
  kpi_ids: [
    { value: 'total_cost_eur', label: 'Energy Cost (€)' },
    { value: 'peak_import_kw', label: 'Peak Import (kW)' },
    { value: 'self_consumption_pct', label: 'Self-consumption %' },
  ],
}

/** API payloads behind `fieldOptions`, for stories that render the whole drawer. */
export const optionApi = {
  environments: [
    { id: 12, name: 'Amsterdam-Noord LEC' },
    { id: 15, name: 'Uppsala Solby' },
  ],
  engines: [{ id: 'digires', name: 'DigiRES', description: 'Built-in engine', license_status: 'licensed' }],
  algorithms: [
    { id: 'milp_highs', name: 'MILP (HiGHS)', description: 'Mixed-integer dispatch', service: 'optimisation' },
    { id: 'rule_based_soc', name: 'Rule-based SoC', description: 'State-of-charge rules', service: 'optimisation' },
    { id: 'mpc', name: 'Model predictive control', description: 'Receding horizon', service: 'optimisation' },
  ],
}

export const proposedPlan: AgentPlan = {
  id: 77,
  conversation_id: conversation.id,
  version: 3,
  content_hash: '9f2c4e81a7b3d0c65e1f',
  payload: {
    service: 'optimisation',
    algorithm_ids: ['milp_highs', 'rule_based_soc'],
    kpi_ids: ['peak_kw', 'self_consumption_pct', 'energy_cost_eur'],
    warnings: ['Intraday prices unavailable — falling back to day-ahead only.', 'BESS round-trip efficiency assumed 92%.'],
  },
  state: 'proposed',
  approved_by: null,
  approved_at: null,
  created_at: '2026-09-22T08:19:00Z',
}

export const approvedPlan: AgentPlan = {
  ...proposedPlan,
  payload: { ...proposedPlan.payload, warnings: [] },
  state: 'approved',
  approved_by: 1,
  approved_at: '2026-09-22T08:20:00Z',
}

export function run(status: AgentRun['status']): AgentRun {
  return {
    id: 1042,
    plan_id: proposedPlan.id,
    status,
    idempotency_key: `plan-${proposedPlan.id}-${proposedPlan.content_hash}`,
    created_at: '2026-09-22T08:20:05Z',
  }
}

/** POST /plans/{id}/approve response: the plan approved, its queued run and the now-running conversation. */
export const approval: PlanApprovalResponse = {
  plan: approvedPlan,
  run: run('queued'),
  conversation: { ...conversation, state: 'running' },
}

let seq = 0
function ev(event_type: string, payload: Record<string, unknown>): AgentEvent {
  seq += 1
  return { sequence: seq, event_type, payload }
}

export const specialistEvents: AgentEvent[] = [
  ev('specialist_pending', { task_name: 'forecast_load', purpose: 'Forecast July electricity demand (LightGBM, MAPE target < 8%)' }),
  ev('specialist_pending', { task_name: 'forecast_pv', purpose: 'Forecast PV output for 450 kWp from KNMI irradiance' }),
  ev('specialist_pending', { task_name: 'optimize_milp', purpose: 'Solve MILP dispatch with HiGHS' }),
  ev('specialist_pending', { task_name: 'optimize_rule_based', purpose: 'Run rule-based SoC dispatch baseline' }),
  ev('specialist_running', { task_name: 'forecast_load', started_at: '2026-09-22T08:20:06Z' }),
  ev('specialist_completed', { task_name: 'forecast_load', summary: 'MAPE 6.4% on hold-out week; peak 598 kW on Jul 24.', finished_at: '2026-09-22T08:20:41Z' }),
  ev('specialist_running', { task_name: 'forecast_pv', started_at: '2026-09-22T08:20:06Z' }),
  ev('specialist_retrying', { task_name: 'forecast_pv', attempt: 2 }),
  ev('specialist_running', { task_name: 'optimize_rule_based', started_at: '2026-09-22T08:20:44Z' }),
  ev('specialist_failed', { task_name: 'optimize_milp', error: 'Solver timeout after 300 s (gap 2.1%)', finished_at: '2026-09-22T08:25:44Z' }),
]

export const allCompletedEvents: AgentEvent[] = [
  ev('specialist_pending', { task_name: 'forecast_load', purpose: 'Forecast July electricity demand' }),
  ev('specialist_completed', { task_name: 'forecast_load', summary: 'MAPE 6.4% on hold-out week.', finished_at: '2026-09-22T08:20:41Z' }),
  ev('specialist_pending', { task_name: 'optimize_milp', purpose: 'Solve MILP dispatch with HiGHS' }),
  ev('specialist_completed', { task_name: 'optimize_milp', summary: 'Peak reduced 598 → 512 kW; € 3,180 saved.', finished_at: '2026-09-22T08:23:10Z' }),
]

export const sendMessageResponse: SendMessageResponse = {
  messages: [
    msg(10, 'assistant', 'Got it. I will add a 1 MWh BESS scenario for the Uppsala Solby community and rerun the comparison.', 6),
  ],
  cards,
  questions: null,
  plan: proposedPlan,
}

export const toolExecEvents: AgentEvent[] = [
  ev('tool_exec', {
    call_id: 'call_1',
    tool: 'run_experiment',
    arguments: { service: 'optimisation', environment_id: 12, algorithm_ids: ['milp_highs'], kpi_ids: ['peak_kw'] },
    result: { run: run('queued') },
    success: true,
    duration_s: 0.214,
  }),
  ev('tool_exec', {
    call_id: 'call_2',
    tool: 'get_explanation_artifact',
    arguments: { artifact_id: 15 },
    error: 'Tool execution failed',
    error_code: 'PermissionError',
    success: false,
    duration_s: 0.031,
  }),
]

/** Server-computed diff between plan v2 and the revised v3 (see PlanResponse.diff). */
export const planRevisionDiff = [
  '--- plan_v2.json',
  '+++ plan_v3.json',
  '@@ -1,9 +1,10 @@',
  ' {',
  '   "algorithm_ids": [',
  '-    "milp_highs"',
  '+    "milp_highs",',
  '+    "rule_based_soc"',
  '   ],',
  '   "kpi_ids": [',
  '     "peak_kw"',
  '   ],',
  '   "service": "optimisation"',
  ' }',
].join('\n')

export const pastConversations: AgentConversation[] = [
  {
    id: 1,
    workspace_id: 1,
    owner_id: 1,
    title: 'Amsterdam-Noord LEC peak shaving',
    state: 'completed',
    created_at: '2026-09-22T08:14:00Z',
    updated_at: '2026-09-22T08:25:00Z',
  },
  {
    id: 2,
    workspace_id: 1,
    owner_id: 1,
    title: 'Uppsala Solby community battery sizing',
    state: 'planning',
    created_at: '2026-09-21T14:30:00Z',
    updated_at: '2026-09-21T15:00:00Z',
  },
  {
    id: 3,
    workspace_id: 1,
    owner_id: 1,
    title: 'Gothenburg district heat pump forecast',
    state: 'failed',
    created_at: '2026-09-18T10:00:00Z',
    updated_at: '2026-09-18T10:15:00Z',
  },
]
