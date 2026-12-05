/**
 * Compliance Report API Client
 * 
 * Phase 5: EU AI Act compliance reports with algorithm summaries, SHAP, rules, and override history.
 */

import { apiFetch } from '@/lib/api/core'

/**
 * Algorithm summary in compliance report
 */
export interface AlgorithmSummary {
  algorithm_used: string
  algorithm_type: string
  objective: string
  total_cost_eur: number | null
  solve_time_s: number | null
  violations: number
  status: string
}

/**
 * SHAP feature importance
 */
export interface ShapFeature {
  name: string
  shap_value: number
}

/**
 * Extracted rule
 */
export interface ExtractedRule {
  if: string
  then: string
  confidence: number
}

/**
 * Override record
 */
export interface OverrideRecord {
  timestamp: string
  user_id?: string
  user?: string
  original_decision: string
  override_action?: string
  action?: string
  reason: string
}

/**
 * Compliance report
 */
export interface ComplianceReport {
  report_id: string
  simulation_id: number
  generated_at: string
  algorithm_summary: AlgorithmSummary
  shap_summary: {
    available: boolean
    top_features?: ShapFeature[]
    disclaimer?: string
    method?: string
  }
  extracted_rules: {
    available: boolean
    rules?: ExtractedRule[]
    total_rules?: number
    fidelity_score?: number
  }
  override_history: {
    available: boolean
    total_overrides: number
    overrides?: OverrideRecord[]
    human_oversight_active: boolean
  }
  compliance_checklist: {
    regulation: string
    risk_category: string
    checks: {
      requirement: string
      status: string
      details: string
    }[]
    certification_status: string
    last_review_date: string
  }
}

/**
 * Get compliance report for a simulation
 */
export async function getComplianceReport(
  simulationId: number,
  options?: {
    include_shap?: boolean
    include_rules?: boolean
    include_override_history?: boolean
    token?: string
  }
): Promise<ComplianceReport> {
  const params = new URLSearchParams()
  if (options?.include_shap !== undefined) {
    params.append('include_shap', String(options.include_shap))
  }
  if (options?.include_rules !== undefined) {
    params.append('include_rules', String(options.include_rules))
  }
  if (options?.include_override_history !== undefined) {
    params.append('include_override_history', String(options.include_override_history))
  }

  const queryString = params.toString()
  const url = `/simulations/${simulationId}/compliance-report${queryString ? '?' + queryString : ''}`

  return apiFetch(url, { token: options?.token })
}

/**
 * Get compliance checklist for a simulation
 */
export async function getComplianceChecklist(
  simulationId: number,
  token?: string,
): Promise<ComplianceReport['compliance_checklist']> {
  return apiFetch(`/simulations/${simulationId}/compliance-checklist`, { token })
}
