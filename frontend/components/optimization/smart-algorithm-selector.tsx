'use client'

import { useState } from 'react'
import {
  Alert,
  AlertDescription,
  Badge,
  Button,
  Card,
  CardContent,
  Collapse,
  CardHeader,
  CardTitle,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Text,
} from '@/components/ui'
import { Lightbulb, ChevronDown, ChevronUp, Zap } from '@/components/ui/solar-icons'
import {
  getAlgorithmRecommendation,
  type AlgorithmRecommendation,
} from '@/lib/api/algorithm-comparison'

interface SmartAlgorithmSelectorProps {
  simulationId: number
  onSelect: (algorithm: string) => void
  selectedAlgorithm?: string
}

const ALGORITHM_DESCRIPTIONS: Record<string, string> = {
  milp: 'MILP (Optimal)',
  sac: 'SAC (deep RL)',
  ppo: 'PPO (deep RL)',
  rule_based: 'Greedy rule-based',
  qmix: 'QMIX (multi-agent)',
}

/** No per-algorithm color overrides; the Badge variant provides the tint. */

export function SmartAlgorithmSelector({
  simulationId,
  onSelect,
  selectedAlgorithm,
}: SmartAlgorithmSelectorProps) {
  const [recommendation, setRecommendation] =
    useState<AlgorithmRecommendation | null>(null)
  const [showDetails, setShowDetails] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const fetchRecommendation = async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await getAlgorithmRecommendation(simulationId, 'balanced')
      setRecommendation(data)
    } catch (err) {
      console.error('Failed to fetch recommendation:', err)
      setError(err instanceof Error ? err.message : 'Unable to load recommendation.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <Card className="mb-4">
      <CardHeader className="pb-3">
        <CardTitle className="flex items-center gap-2 text-sm">
          <Lightbulb className="h-4 w-4 text-(--warning-solid)" aria-hidden="true" />
          Algorithm recommendation
        </CardTitle>
      </CardHeader>
      <CardContent>
        {!recommendation && (
          <Button
            variant="outline"
            size="sm"
            onClick={fetchRecommendation}
            loading={loading}
          >
            {!loading && <Zap className="h-4 w-4" data-icon="inline-start" aria-hidden="true" />}
            {loading ? 'Analyzing…' : 'Get smart recommendation'}
          </Button>
        )}

        {recommendation && (
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Text as="span" variant="eyebrow" tone="muted">Recommended</Text>
                <Badge variant="brand">
                  {ALGORITHM_DESCRIPTIONS[recommendation.algorithm] ||
                    recommendation.algorithm}
                </Badge>
              </div>
              <Text as="span" size="sm" tone="soft">
                Confidence: <Text as="span" mono className="text-numeric">{(recommendation.confidence * 100).toFixed(0)}%</Text>
              </Text>
            </div>

            <Button
              variant="ghost"
              size="sm"
              className="gap-1 text-(--text-soft) hover:text-(--text-default)"
              onClick={() => setShowDetails(!showDetails)}
              aria-expanded={showDetails}
              aria-controls="recommendation-rationale"
            >
              {showDetails ? (
                <ChevronUp className="h-3 w-3" aria-hidden="true" />
              ) : (
                <ChevronDown className="h-3 w-3" aria-hidden="true" />
              )}
              {showDetails ? 'Hide' : 'Show'} rationale
            </Button>

            <Collapse open={showDetails} className="mb-0" innerClassName="pb-3">
              <Text size="sm" tone="soft" id="recommendation-rationale">
                {recommendation.rationale}
              </Text>
            </Collapse>

            <div className="flex gap-2">
              <Button
                size="sm"
                onClick={() => onSelect(recommendation.algorithm)}
                className="flex-1"
              >
                Use recommended
              </Button>
              <Select
                value={selectedAlgorithm || ''}
                onValueChange={onSelect}
              >
                <SelectTrigger aria-label="Choose algorithm" className="flex-1">
                  <SelectValue placeholder="Choose algorithm..." />
                </SelectTrigger>
                <SelectContent>
                  {Object.entries(ALGORITHM_DESCRIPTIONS).map(
                    ([key, label]) => (
                      <SelectItem key={key} value={key}>
                        {label}
                      </SelectItem>
                    )
                  )}
                </SelectContent>
              </Select>
            </div>
          </div>
        )}

        {error && (
          <Alert variant="danger" size="compact" role="alert" className="mt-3">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        {!recommendation && (
          <Text size="sm" tone="soft" className="mt-2">
            Get an AI-powered recommendation based on your scenario
            characteristics.
          </Text>
        )}
      </CardContent>
    </Card>
  )
}
