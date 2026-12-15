// Adapted from oh-my-pi collab-web packages/collab-web/src/tool-render/registry.ts (MIT, © Mario Zechner / Stencil Labs)
import { genericRenderer } from './generic'
import { envelopeData } from './outcome'
import { collectInputsRenderer } from './tools/collect-inputs'
import { datasetInspectRenderer } from './tools/dataset-inspect'
import { explanationRenderer } from './tools/explanation'
import { forecastPipelineRenderer } from './tools/forecast-pipeline'
import { DiffDetailsSchema, diffRenderer } from './tools/plan-diff'
import { planProposeRenderer } from './tools/plan-propose'
import { runExperimentRenderer } from './tools/run-experiment'
import {
  compareRunsBaselineDeltaRenderer,
  getEnvironmentSummaryRenderer,
  listEnvironmentsRenderer,
  listSimulationRunsRenderer,
  listStudyReferencesRenderer,
} from './tools/study-archive'
import type { ToolRenderer, ToolResultLike } from './types'

const TOOL_RENDERERS: Readonly<Record<string, ToolRenderer>> = {
  run_experiment: runExperimentRenderer,
  plan_propose: planProposeRenderer,
  collect_inputs: collectInputsRenderer,
  plan_diff: diffRenderer,
  forecast_pipeline: forecastPipelineRenderer,
  dataset_inspect: datasetInspectRenderer,
  get_explanation_artifact: explanationRenderer,
  get_evidence_block: explanationRenderer,
  list_environments: listEnvironmentsRenderer,
  get_environment_summary: getEnvironmentSummaryRenderer,
  list_simulation_runs: listSimulationRunsRenderer,
  compare_runs_baseline_delta: compareRunsBaselineDeltaRenderer,
  list_study_references: listStudyReferencesRenderer,
}

/** Registered renderer, else the diff renderer when details carry a `diff`, else generic. */
export function resolveToolRenderer(name: string, result?: ToolResultLike): ToolRenderer {
  if (Object.hasOwn(TOOL_RENDERERS, name)) return TOOL_RENDERERS[name]
  if (result && !result.isError && DiffDetailsSchema.safeParse(envelopeData(result)).success) return diffRenderer
  return genericRenderer
}
