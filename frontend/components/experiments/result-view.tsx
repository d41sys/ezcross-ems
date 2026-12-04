'use client'

import { FileBarChart } from '@/components/ui/solar-icons'
import type { Experiment } from '@/lib/api/experiments'
import { Card, CardContent, CardStat, CodeBlock, EmptyState, Text } from '@/components/ui'

interface ResultViewProps {
  experiment: Experiment
}

export function ResultView({ experiment }: ResultViewProps) {
  if (!experiment.results) {
    return (
      <EmptyState
        icon={<FileBarChart />}
        title="No results available yet."
      />
    )
  }

  return (
    <div className="space-y-4">
      {/* KPIs */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {Object.entries(experiment.results.metrics).map(([key, value]) => (
          <Card key={key}>
            <CardContent className="p-5">
              <CardStat label={key} value={String(value)} />
            </CardContent>
          </Card>
        ))}
      </div>

      {/* Raw output */}
      {experiment.results.rawOutput && (
        <div className="space-y-2">
          <Text variant="eyebrow" tone="muted">Raw output</Text>
          <CodeBlock
            language="json"
            code={
              typeof experiment.results.rawOutput === 'string'
                ? experiment.results.rawOutput
                : JSON.stringify(experiment.results.rawOutput, null, 2)
            }
            filename="raw-output.json"
            footer="Raw execution output"
            bodyClassName="max-h-48"
          />
        </div>
      )}
    </div>
  )
}
