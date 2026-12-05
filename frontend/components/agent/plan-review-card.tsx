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

  return (
    <AgentBlock
      title="Experiment plan"
      icon={<ListChecks />}
      meta={
        <>
          <div className="flex items-center gap-1.5">
            <AgentStatusGlyph tone={state.tone} />
            <Text as="span" className="whitespace-nowrap text-eyebrow-sm text-(--text-soft)">
              {state.label}
            </Text>
          </div>
          <Text as="span" size="xs" mono tone="muted" className="whitespace-nowrap">
            v{plan.version} · {plan.content_hash.slice(0, 7)}
          </Text>
        </>
      }
      footer={
        <div className="flex w-full min-w-0 flex-col gap-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <Text as="span" variant="caption" className="whitespace-nowrap">
              <Text as="span" mono tone="default">
                {confirmed}/{cards.length}
              </Text>{' '}
              inputs confirmed
            </Text>
            {plan.state === 'approved' ? (
              <Text as="span" variant="caption" tone="success" weight="medium" className="ml-auto flex items-center gap-1.5 whitespace-nowrap">
                <Check className="size-3.5" aria-hidden="true" />
                Plan approved
              </Text>
            ) : (
              awaiting &&
              onApprove &&
              blocking.length === 0 && (
                <Button type="button" size="sm" loading={approving} className="ml-auto" onClick={() => void approve()}>
                  {!approving && <Check aria-hidden="true" />}
                  Approve
                </Button>
              )
            )}
          </div>
          {awaiting && onApprove && blocking.length > 0 && (
            <>
              <Text
                as="span"
                id={`plan-${plan.id}-blocked`}
                variant="caption"
                tone="danger"
                className="w-full whitespace-normal break-words"
              >
                Fix {blocking.join(', ')}
              </Text>
              <div className="flex justify-end">
                <Button
                  type="button"
                  size="sm"
                  loading={approving}
                  disabled
                  aria-describedby={`plan-${plan.id}-blocked`}
                  onClick={() => void approve()}
                >
                  {!approving && <Check aria-hidden="true" />}
                  Approve
                </Button>
              </div>
            </>
          )}
        </div>
      }
    >
      <dl className="grid grid-cols-[88px_1fr] gap-x-3 gap-y-2 px-3 py-3">
        {rows.map(row => (
          <div key={row.label} className="contents">
            <Text as="dt" variant="eyebrow" className="leading-5">
              {row.label}
            </Text>
            <dd className="flex min-w-0 flex-wrap gap-x-3 gap-y-0.5">
              {row.values.map(value => (
                <Text key={value} as="span" size="xs" mono tone="default" className="leading-5">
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
