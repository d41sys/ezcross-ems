'use client'

import { Info } from '@/components/ui/solar-icons'
import { Alert, AlertDescription, AlertTitle, Text } from '@/components/ui'

interface XAIDisclaimerProps {
  variant?: 'default' | 'compact'
  className?: string
}

/**
 * XAIDisclaimerBanner — "importance ≠ causation" notice shown with every SHAP view,
 * so users do not read feature importance as a causal effect.
 */
export function XAIDisclaimerBanner({ variant = 'default', className }: XAIDisclaimerProps) {
  if (variant === 'compact') {
    return (
      <Alert variant="info" size="compact" className={className}>
        <AlertDescription>Feature importance indicates correlation strength, not causation.</AlertDescription>
      </Alert>
    )
  }

  return (
    <Alert variant="info" className={className}>
      <AlertTitle>Understanding feature importance</AlertTitle>
      <AlertDescription>
        SHAP values show how much each feature contributes to the model&apos;s prediction.{' '}
        <Text as="span" weight="semibold">
          High importance indicates strong correlation, not causation.
        </Text>{' '}
        A feature may rank high because it reflects other underlying causes, not because changing it would directly
        alter outcomes. For causal analysis, use the &ldquo;What-if&rdquo; counterfactual tool to test parameter changes.
      </AlertDescription>
    </Alert>
  )
}

/** InlineXAIDisclaimer — one-line hint for tight spots (next to chart titles). */
export function InlineXAIDisclaimer() {
  return (
    <Text as="span" size="sm" tone="soft" className="inline-flex items-center gap-1">
      <Info className="size-3.5" aria-hidden="true" />
      Correlation, not causation
    </Text>
  )
}

interface ConfidenceIntervalDisclaimerProps {
  algorithmName: string
  runCount?: number
  className?: string
}

/** ConfidenceIntervalDisclaimer — stochastic algorithms (SAC, PPO, QMIX) plot mean ± std over several runs. */
export function ConfidenceIntervalDisclaimer({ algorithmName, runCount = 3, className }: ConfidenceIntervalDisclaimerProps) {
  return (
    <Alert variant="warning" size="compact" className={className}>
      <AlertDescription>
        {algorithmName} is stochastic. Results show mean ± std deviation from {runCount} runs. Shaded area indicates
        variance.
      </AlertDescription>
    </Alert>
  )
}
