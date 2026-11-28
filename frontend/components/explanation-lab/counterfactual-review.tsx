'use client'

import { useState } from 'react'
import { Alert, Button, Card, CodeBlock, Text, type CodeBlockTab } from '@/components/ui'

interface CounterfactualProposal {
  id: number
  parameter_changes: Record<string, unknown>
  held_fixed: Record<string, unknown>
  constraints: Record<string, unknown>
  state: string
  content_hash: string
  version: number
}

interface CounterfactualReviewProps {
  proposal: CounterfactualProposal | null
  onRun: (version: number, hash: string, idempotencyKey: string) => void
}

export function CounterfactualReview({ proposal, onRun }: CounterfactualReviewProps) {
  const [running, setRunning] = useState(false)

  if (!proposal) return null

  const handleRun = () => {
    setRunning(true)
    onRun(proposal.version, proposal.content_hash, `cf-${proposal.id}-run-${Date.now()}`)
  }

  const tabs: CodeBlockTab[] = [
    { label: 'Changes', code: JSON.stringify(proposal.parameter_changes, null, 2), language: 'json' },
  ]
  if (Object.keys(proposal.held_fixed).length > 0) {
    tabs.push({ label: 'Held fixed', code: JSON.stringify(proposal.held_fixed, null, 2), language: 'json' })
  }

  return (
    <Card className="p-4">
      <div className="mb-3 flex items-center justify-between gap-2">
        <Text variant="eyebrow" tone="muted">Counterfactual proposal</Text>
        <Text mono size="xs" tone="soft">v{proposal.version}</Text>
      </div>
      <CodeBlock tabs={tabs} copyable={false} bodyClassName="max-h-48 text-xs" />
      <Alert variant="warning" size="compact" className="mt-2">
        <Text size="xs" tone="warning">This is a model outcome, not a causal effect.</Text>
      </Alert>
      {proposal.state === 'proposed' && (
        <Button type="button" onClick={handleRun} loading={running} className="mt-3 w-full">
          {running ? 'Running…' : 'Run counterfactual'}
        </Button>
      )}
    </Card>
  )
}
