import type { ExplanationSelection, ExplanationMode } from '@/types/explanation-artifact'

const DEFAULT_SELECTION: ExplanationSelection = {
  artifactVersion: 1,
  scope: 'global',
  target: '',
  start: null,
  end: null,
  comparison: null,
  cohort: null,
  mode: 'guided',
}

function normalizeArtifactVersion(value: unknown, fallback = 1): number {
  if (typeof value === 'number') {
    return Number.isSafeInteger(value) && value >= 1 ? value : fallback
  }
  if (typeof value === 'string') {
    const trimmed = value.trim()
    if (!/^\d+$/.test(trimmed)) return fallback
    const parsed = Number(trimmed)
    return Number.isSafeInteger(parsed) && parsed >= 1 ? parsed : fallback
  }
  return fallback
}

function normalizeMode(value: unknown, fallback: ExplanationMode = 'guided'): ExplanationMode {
  return value === 'guided' || value === 'expert' ? value : fallback
}

function normalizeScope(value: unknown, fallback = 'global'): string {
  return typeof value === 'string' && value.trim().length > 0 ? value.trim() : fallback
}

function normalizeOptionalString(value: unknown): string | null {
  return typeof value === 'string' && value.trim().length > 0 ? value : null
}

/** Create a new selection, returning a new immutable object. */
export function createSelection(
  overrides: Partial<ExplanationSelection> = {},
): ExplanationSelection {
  const safeOverrides = overrides && typeof overrides === 'object' ? overrides : {}
  return {
    artifactVersion: normalizeArtifactVersion(
      safeOverrides.artifactVersion,
      DEFAULT_SELECTION.artifactVersion,
    ),
    scope: normalizeScope(safeOverrides.scope, DEFAULT_SELECTION.scope),
    target: typeof safeOverrides.target === 'string' ? safeOverrides.target : DEFAULT_SELECTION.target,
    start: normalizeOptionalString(safeOverrides.start),
    end: normalizeOptionalString(safeOverrides.end),
    comparison: normalizeOptionalString(safeOverrides.comparison),
    cohort: normalizeOptionalString(safeOverrides.cohort),
    mode: normalizeMode(safeOverrides.mode, DEFAULT_SELECTION.mode),
  }
}

/** Update a selection immutably. */
export function updateSelection(
  current: ExplanationSelection,
  updates: Partial<ExplanationSelection>,
): ExplanationSelection {
  const base = createSelection(current)
  const safeUpdates = updates && typeof updates === 'object' ? updates : {}

  return {
    artifactVersion:
      safeUpdates.artifactVersion !== undefined
        ? normalizeArtifactVersion(safeUpdates.artifactVersion, base.artifactVersion)
        : base.artifactVersion,
    scope:
      safeUpdates.scope !== undefined
        ? normalizeScope(safeUpdates.scope, base.scope)
        : base.scope,
    target:
      safeUpdates.target !== undefined && typeof safeUpdates.target === 'string'
        ? safeUpdates.target
        : base.target,
    start:
      safeUpdates.start !== undefined
        ? normalizeOptionalString(safeUpdates.start)
        : base.start,
    end:
      safeUpdates.end !== undefined
        ? normalizeOptionalString(safeUpdates.end)
        : base.end,
    comparison:
      safeUpdates.comparison !== undefined
        ? normalizeOptionalString(safeUpdates.comparison)
        : base.comparison,
    cohort:
      safeUpdates.cohort !== undefined
        ? normalizeOptionalString(safeUpdates.cohort)
        : base.cohort,
    mode:
      safeUpdates.mode !== undefined
        ? normalizeMode(safeUpdates.mode, base.mode)
        : base.mode,
  }
}

/** Serialize selection to URL search params. */
export function selectionToParams(sel: ExplanationSelection): URLSearchParams {
  const normalized = createSelection(sel)
  const params = new URLSearchParams()
  params.set('artifact', String(normalized.artifactVersion))
  params.set('target', normalized.target)
  params.set('mode', normalized.mode)
  if (normalized.scope !== 'global') params.set('scope', normalized.scope)
  if (normalized.start) params.set('start', normalized.start)
  if (normalized.end) params.set('end', normalized.end)
  if (normalized.comparison) params.set('comparison', normalized.comparison)
  if (normalized.cohort) params.set('cohort', normalized.cohort)
  return params
}

/** Deserialize selection from URL search params. */
export function paramsToSelection(params: URLSearchParams): ExplanationSelection {
  if (!params || typeof params.get !== 'function') {
    return createSelection()
  }
  return {
    artifactVersion: normalizeArtifactVersion(params.get('artifact'), 1),
    scope: normalizeScope(params.get('scope'), 'global'),
    target: params.get('target') ?? '',
    start: normalizeOptionalString(params.get('start')),
    end: normalizeOptionalString(params.get('end')),
    comparison: normalizeOptionalString(params.get('comparison')),
    cohort: normalizeOptionalString(params.get('cohort')),
    mode: normalizeMode(params.get('mode'), 'guided'),
  }
}
