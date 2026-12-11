'use client'

import { startTransition, useEffect, useState } from 'react'
import { Lightbulb } from '@/components/ui/solar-icons'
import { Card, CardContent, CardHeader, CardTitle, Text } from '@/components/ui'
import { ShapChart } from './shap-chart'
import { InlineXAIDisclaimer } from './xai-disclaimer'
import { getShapSummary, type ShapSummaryResponse } from '@/lib/api/explanations'

export interface ShapExplanationPanelProps {
  simulationId: number
  algorithm: string
  token: string
  className?: string
}

/**
 * SHAP explanation panel for optimization results.
 * Phase 1: Displays aggregated feature importance across all hours.
 * Shows loading state while background Celery task computes explanations.
 */
export function ShapExplanationPanel({
  simulationId,
  algorithm,
  token,
  className,
}: ShapExplanationPanelProps) {
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [data, setData] = useState<ShapSummaryResponse | null>(null)
  const [retryCount, setRetryCount] = useState(0)

  useEffect(() => {
    let mounted = true
    let pollTimer: NodeJS.Timeout | null = null

    async function fetchExplanation() {
      try {
        setLoading(true)
        setError(null)
        const summary = await getShapSummary(simulationId, token)
        if (mounted) {
          startTransition(() => {
            setData(summary)
            setLoading(false)
          })
        }
      } catch (err) {
        if (mounted) {
          // If explanation is not ready yet, retry after delay
          if (err instanceof Error && err.message.includes('404')) {
            // Explanation still computing - poll again
            if (retryCount < 10) {
              pollTimer = setTimeout(() => {
                if (mounted) {
                  setRetryCount(prev => prev + 1)
                }
              }, 3000) // Poll every 3 seconds
            } else {
              startTransition(() => {
                setError('SHAP computation is taking longer than expected. Please refresh the page.')
                setLoading(false)
              })
            }
          } else {
            startTransition(() => {
              setError(err instanceof Error ? err.message : 'Failed to load SHAP explanation')
              setLoading(false)
            })
          }
        }
      }
    }

    void fetchExplanation()

    return () => {
      mounted = false
      if (pollTimer) clearTimeout(pollTimer)
    }
  }, [simulationId, token, retryCount])

  function handleRetry() {
    setRetryCount(0)
    setError(null)
    setLoading(true)
  }

  const loadingMessage = (
    <>
      Computing SHAP feature importance…
      {retryCount > 0 && ` (attempt ${retryCount + 1}/10)`}
    </>
  )

  return (
    <Card
      as="section"
      loading={loading}
      loadingLabel={loadingMessage}
      error={error}
      onRetry={handleRetry}
      className={className}
    >
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          <Lightbulb className="size-4 text-(--text-soft)" aria-hidden="true" />
          Explainability (SHAP)
        </CardTitle>
      </CardHeader>
      <CardContent>
      {data && (
        <>
          <div className="mb-4">
            <Text size="sm" tone="soft">
              {algorithm} · <Text as="span" mono className="text-numeric">{data.num_hours_explained}</Text> hours explained
              {data.total_computation_time_s != null && (
                <>
                  {' · '}
                  <Text as="span" mono className="text-numeric">{data.total_computation_time_s.toFixed(2)}s</Text>
                </>
              )}
            </Text>
          </div>
          <div className="mb-4">
            <InlineXAIDisclaimer />
          </div>
          <ShapChart
            featureImportance={Object.fromEntries(
              data.feature_summary.map(f => [f.feature_name, f.mean_importance])
            )}
            topFeatures={[...data.feature_summary]
              .sort((a, b) => Math.abs(b.mean_importance) - Math.abs(a.mean_importance))
              .slice(0, 5)
              .map(f => f.feature_name)
            }
            algorithm={algorithm}
            computationTime={data.total_computation_time_s}
          />
          <div className="mt-4 rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-3">
            <Text variant="eyebrow" tone="muted" className="mb-2">Top drivers</Text>
            <div className="space-y-1">
              {data.feature_summary.slice(0, 3).map((feature, idx) => (
                <div key={feature.feature_name} className="flex items-baseline gap-2">
                  <Text size="sm" weight="bold" mono className="text-numeric">
                    {idx + 1}.
                  </Text>
                  <Text size="sm" className="flex-1">
                    {feature.feature_name}
                  </Text>
                  <Text size="sm" weight="semibold" tone="soft" mono className="text-numeric">
                    {(feature.mean_importance * 100).toFixed(1)}%
                  </Text>
                </div>
              ))}
            </div>
          </div>
        </>
      )}
      </CardContent>
    </Card>
  )
}
