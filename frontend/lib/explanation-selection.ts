import type { ExplanationSelection, ExplanationMode } from '@/types/explanation-artifact'

/** Create a new selection, returning a new immutable object. */
export function createSelection(
  overrides: Partial<ExplanationSelection> = {},
): ExplanationSelection {
  return {
    artifactVersion: 1,
    scope: 'global',
    target: '',
    start: null,
    end: null,
    comparison: null,
    cohort: null,
    mode: 'guided',
    ...overrides,
  }
}

/** Update a selection immutably. */
export function updateSelection(
  current: ExplanationSelection,
  updates: Partial<ExplanationSelection>,
): ExplanationSelection {
  return { ...current, ...updates }
}

/** Serialize selection to URL search params. */
export function selectionToParams(sel: ExplanationSelection): URLSearchParams {
  const params = new URLSearchParams()
  params.set('artifact', String(sel.artifactVersion))
  params.set('target', sel.target)
  params.set('mode', sel.mode)
  if (sel.scope !== 'global') params.set('scope', sel.scope)
  if (sel.start) params.set('start', sel.start)
  if (sel.end) params.set('end', sel.end)
  if (sel.comparison) params.set('comparison', sel.comparison)
  if (sel.cohort) params.set('cohort', sel.cohort)
  return params
}

/** Deserialize selection from URL search params. */
export function paramsToSelection(params: URLSearchParams): ExplanationSelection {
  return {
    artifactVersion: Number(params.get('artifact') ?? 1),
    scope: params.get('scope') ?? 'global',
    target: params.get('target') ?? '',
    start: params.get('start'),
    end: params.get('end'),
    comparison: params.get('comparison'),
    cohort: params.get('cohort'),
    mode: (params.get('mode') as ExplanationMode) ?? 'guided',
  }
}
