'use client'

import { useState } from 'react'
import {
  Alert,
  AlertDescription,
  AlertTitle,
  Badge,
  Button,
  Card,
  EmptyState,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
  ToggleGroup,
  ToggleGroupItem,
} from '@/components/ui'
import { MessageSquare, Lightbulb, BarChart3 } from 'lucide-react'
import { cn } from '@/lib/utils'

interface ExplanationData {
  hour: number
  explanation: string
  template_used: string
  confidence: number
  level: string
  state_snapshot: {
    price: number
    soc: number | null
    action: string
    grid_import: number
    grid_export: number
  }
}

interface DispatchDataPoint {
  hour: number
  asset: string
  value: number
}

interface ExplanationPanelProps {
  simulationId: number
  currentHour: number
  dispatchData?: DispatchDataPoint[]
  className?: string
}

/**
 * ExplanationPanel — Per-hour natural language explanation of optimization decisions.
 * Phase 1: Simple/detailed toggle, confidence warnings, template badges.
 */
export function ExplanationPanel({
  simulationId,
  currentHour,
  dispatchData: _dispatchData,
  className,
}: ExplanationPanelProps) {
  const [explanation, setExplanation] = useState<ExplanationData | null>(null)
  const [loading, setLoading] = useState(false)
  const [level, setLevel] = useState<'simple' | 'detailed'>('simple')

  const fetchExplanation = async (hour: number) => {
    setLoading(true)
    try {
      const response = await fetch(
        `/api/v1/simulations/${simulationId}/explain/${hour}?level=${level}`
      )
      if (response.ok) {
        const data = await response.json()
        setExplanation(data)
      }
    } catch (error) {
      console.error('Failed to fetch explanation:', error)
    } finally {
      setLoading(false)
    }
  }

  return (
    <Card className={cn('p-6', className)}>
      <div className="flex items-center gap-2 mb-1">
        <MessageSquare className="size-5 text-(--info-solid)" aria-hidden="true" />
        <Text size="lg" className="font-semibold">Explanation</Text>
      </div>
      <Text size="sm" className="mb-5" tone="soft">
        Natural language explanation of optimization decisions at each hour.
      </Text>

      <Tabs defaultValue="text">
        <TabsList className="mb-4">
          <TabsTrigger value="text" icon={MessageSquare}>Text explanation</TabsTrigger>
          <TabsTrigger value="shap" icon={BarChart3}>Feature importance</TabsTrigger>
        </TabsList>

        <TabsContent value="text" className="space-y-4">
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() => fetchExplanation(currentHour)}
              loading={loading}
            >
              {loading ? 'Loading…' : `Explain hour ${currentHour}`}
            </Button>
            <ToggleGroup
              type="single"
              size="sm"
              value={level}
              onValueChange={(v) => setLevel(v as typeof level)}
              aria-label="Explanation detail level"
            >
              <ToggleGroupItem value="simple">Simple</ToggleGroupItem>
              <ToggleGroupItem value="detailed">Detailed</ToggleGroupItem>
            </ToggleGroup>
          </div>

          {explanation && (
            <div className="space-y-3" role="region" aria-live="polite" aria-label={`Explanation for hour ${explanation.hour}`}>
              <div className="rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-4">
                <Text size="sm">{explanation.explanation}</Text>
              </div>

              <div className="flex items-center gap-2">
                <Badge variant="neutral">
                  {explanation.template_used}
                </Badge>
                <Text size="sm" tone="soft">
                  Confidence: <Text as="span" mono className="text-numeric">{(explanation.confidence * 100).toFixed(0)}%</Text>
                </Text>
              </div>

              {explanation.confidence < 0.8 && (
                <Alert variant="warning" role="status">
                  <AlertTitle>Low confidence explanation</AlertTitle>
                  <AlertDescription>
                    This explanation may not fully capture the optimization
                    logic. Check the SHAP chart for feature importance.
                  </AlertDescription>
                </Alert>
              )}

              <div className="flex items-center gap-2">
                <Lightbulb className="h-3 w-3 text-(--text-soft)" aria-hidden="true" />
                <Text size="sm" tone="soft">
                  Importance shows correlation, not causation. For detailed
                  analysis, see the SHAP feature importance chart.
                </Text>
              </div>
            </div>
          )}

          {!explanation && !loading && (
            <EmptyState
              size="compact"
              icon={<MessageSquare />}
              description={`Click the button above to get a natural language explanation of the optimization decision at hour ${currentHour}.`}
            />
          )}
        </TabsContent>

        <TabsContent value="shap">
          <EmptyState
            size="compact"
            icon={<BarChart3 />}
            title="SHAP feature importance is available in the Explainability tab above."
            description="The full SHAP analysis shows aggregated feature importance across all hours."
          />
        </TabsContent>
      </Tabs>
    </Card>
  )
}
