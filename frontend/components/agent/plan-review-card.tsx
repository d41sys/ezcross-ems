'use client'

import { useState } from 'react'
import { AlertTriangle, Check, ListChecks } from '@/components/ui/solar-icons'
import { Button, Text } from '@/components/ui'
import type { AgentPlan, InputCard, PlanState } from '@/types/agent'
import { AgentBlock, AgentStatusGlyph, type AgentStatusTone } from './agent-primitives'

interface PlanReviewCardProps {
  plan: AgentPlan
  /** Input cards the plan was built from; the footer shows how many are confirmed. */
  cards: InputCard[]
  /** Approves this plan version and starts its run. Omit where approval is not available (read-only). */
  onApprove?: () => Promise<void> | void
}

const STATE_META: Record<PlanState, { label: string; tone: AgentStatusTone }> = {
  collecting: { label: 'Collecting', tone: 'pending' },
  valid: { label: 'Valid', tone: 'pending' },
  proposed: { label: 'Awaiting approval', tone: 'warning' },
  approved: { label: 'Approved', tone: 'done' },
  superseded: { label: 'Superseded', tone: 'idle' },
  revoked: { label: 'Revoked', tone: 'idle' },
}

const strings = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : typeof value === 'string' ? [value] : []

/**
 * Codex plan approval cell: one status indicator in the header, plain mono
 * values per row (no chips), warnings as a quiet list, and a single Approve
 * action that starts the run.
 */
export function PlanReviewCard({ plan, cards, onApprove }: PlanReviewCardProps) {
  const [approving, setApproving] = useState(false)
  const payload = plan.payload
  const rows = [
    { label: 'Service', values: strings(payload.service) },
    { label: 'Algorithms', values: strings(payload.algorithm_ids) },
    { label: 'KPIs', values: strings(payload.kpi_ids) },
  ].filter(row => row.values.length > 0)
  const warnings = strings(payload.warnings)
  const confirmed = cards.filter(c => c.status === 'confirmed').length
  const state = STATE_META[plan.state] ?? STATE_META.proposed
  const awaiting = plan.state === 'proposed'
  // Mirrors the server rule (`validate_plan_inputs`): invalid or unavailable inputs block the run.
  const blocking = cards.filter(c => c.status === 'invalid' || c.status === 'unavailable').map(c => c.field)

  const approve = async () => {
    setApproving(true)
    try {
      await onApprove?.()
    } finally {
      setApproving(false)
    }
  }

  const blocked = awaiting && Boolean(onApprove) && blocking.length > 0

  return (
    <AgentBlock
      title="Experiment plan"
      icon={<ListChecks />}
      meta={
        <>
          <div className="flex items-center gap-1.5">
            <AgentStatusGlyph tone={state.tone} />
            <Text as="span" size="xs" tone="soft" className="whitespace-nowrap">
              {state.label}
            </Text>
          </div>
          <Text as="span" size="xs" tone="muted" title={`Content hash ${plan.content_hash}`} className="whitespace-nowrap tabular-nums">
            v{plan.version}
          </Text>
        </>
      }
      footer={
        <div className="flex w-full min-w-0 items-end gap-3">
          <div className="flex min-h-7 min-w-0 flex-1 flex-col justify-center gap-0.5 py-1 pl-2">
            <Text as="span" variant="caption" className="tabular-nums">
              {confirmed}/{cards.length} inputs confirmed
            </Text>
            {blocked && (
              <Text as="span" id={`plan-${plan.id}-blocked`} variant="caption" tone="danger" className="wrap-anywhere">
                Fix {blocking.join(', ')}
              </Text>
            )}
          </div>
          {plan.state === 'approved' ? (
            <Text as="span" variant="caption" tone="success" weight="medium" className="flex h-7 shrink-0 items-center gap-1.5 whitespace-nowrap pr-2">
              <Check className="size-3.5" aria-hidden="true" />
              Plan approved
            </Text>
          ) : (
            awaiting &&
            onApprove && (
              <Button
                type="button"
                size="sm"
                className="shrink-0"
                loading={approving}
                disabled={blocked}
                aria-describedby={blocked ? `plan-${plan.id}-blocked` : undefined}
                onClick={() => void approve()}
              >
                {!approving && <Check aria-hidden="true" />}
                Approve
              </Button>
            )
          )}
        </div>
      }
    >
      <dl className="grid grid-cols-[88px_1fr] gap-x-3 gap-y-2 p-3">
        {rows.map(row => (
          <div key={row.label} className="contents">
            <Text as="dt" size="sm" tone="muted" className="leading-5">
              {row.label}
            </Text>
            <dd className="flex min-w-0 flex-wrap gap-x-3 gap-y-0.5">
              {row.values.map(value => (
                <Text key={value} as="span" size="sm" tone="default" className="leading-5 wrap-anywhere">
                  {value}
                </Text>
              ))}
            </dd>
          </div>
        ))}
      </dl>

      {warnings.length > 0 && (
        <ul className="flex flex-col gap-1.5 border-t border-(--border-subtle) px-3 py-2.5" aria-label="Plan warnings">
          {warnings.map(warning => (
            <li key={warning} className="flex items-start gap-2">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-(--warning-foreground)" aria-hidden="true" />
              <Text as="span" variant="caption" tone="soft" leading="snug">
                {warning}
              </Text>
            </li>
          ))}
        </ul>
      )}
    </AgentBlock>
  )
}
