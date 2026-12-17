"use client"

import { useEffect, useState, startTransition } from "react"
import {
  Alert,
  Badge,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Skeleton,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'
import { getModelComparison, type ModelComparisonResponse } from "@/lib/api/models"
import { cn } from "@/lib/utils"

interface ModelComparisonTableProps {
  token?: string
}

export default function ModelComparisonTable({ token }: ModelComparisonTableProps = {}) {
  const [data, setData] = useState<ModelComparisonResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    async function fetchComparison() {
      try {
        setLoading(true)
        const result = await getModelComparison({ token })
        if (cancelled) return
        startTransition(() => {
          setData(result)
          setError(null)
          setLoading(false)
        })
      } catch (err) {
        if (cancelled) return
        startTransition(() => {
          setError(err instanceof Error ? err.message : "Failed to load model comparison")
          setLoading(false)
        })
      }
    }

    fetchComparison()
    return () => {
      cancelled = true
    }
  }, [token])

  if (loading) {
    return (
      <div className="flex flex-col gap-4" aria-label="Loading model comparison">
        <Skeleton className="h-32 w-full rounded-lg" />
        <Skeleton className="h-96 w-full rounded-lg" />
      </div>
    )
  }

  if (error) {
    return <Alert variant="danger" title="Error" description={error} />
  }

  if (!data) return null


  const sortedModels = [...data.models].sort((a, b) => {
    if (a.smape == null && b.smape == null) return 0
    if (a.smape == null) return 1
    if (b.smape == null) return -1
    return a.smape - b.smape
  })
  const bestModel = data.best_model
    ? sortedModels.find((model) => model.id === data.best_model)
    : undefined

  const formatMetric = (value: number | null, digits: number) =>
    value == null ? '—' : value.toFixed(digits)

  const statusLabel = (status: typeof sortedModels[number]['status']) =>
    status === 'available' ? 'Available' : status === 'trained' ? 'Trained' : 'Placeholder'
  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle>Comparison summary</CardTitle>
          <CardDescription>
            Dataset: {data.dataset} · Processing time: <Text as="span" mono>{data.comparison_time_ms.toFixed(1)}ms</Text>
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex items-center gap-2">
            <Text size="sm" tone="soft">Best performing model:</Text>
            {bestModel ? (
              <Badge variant="success" size="sm">{bestModel.name}</Badge>
            ) : (
              <Text size="sm" tone="muted">No measured benchmark winner</Text>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Comparison Table */}
      <Card>
        <CardHeader>
          <CardTitle>Model performance metrics</CardTitle>
          <CardDescription>
            Lower SMAPE, MAE, and RMSE are better. Higher R² is better.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Table aria-label="Model comparison performance metrics">
            <TableHeader>
              <TableRow>
                <TableHead>Model</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">SMAPE (%)</TableHead>
                <TableHead className="text-right">MAE</TableHead>
                <TableHead className="text-right">RMSE</TableHead>
                <TableHead className="text-right">R²</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {sortedModels.map((model) => {
                const isBest = model.id === data.best_model

                return (
                  <TableRow
                    key={model.id}
                    className={cn(isBest && "bg-(--success-surface)")}
                  >
                    <TableCell>
                      <div className="flex items-center gap-2">
                        <Text weight="medium" className="text-(--text-default)">{model.name}</Text>
                        {isBest && <Badge variant="success" size="sm">Best</Badge>}
                      </div>
                    </TableCell>
                    <TableCell>
                      <Badge variant={model.status === "available" ? "info" : model.status === "trained" ? "success" : "neutral"} size="sm">
                        {statusLabel(model.status)}
                      </Badge>
                    </TableCell>
                    <TableCell numeric>
                      {formatMetric(model.smape, 2)}
                    </TableCell>
                    <TableCell numeric>
                      {formatMetric(model.mae, 2)}
                    </TableCell>
                    <TableCell numeric>
                      {formatMetric(model.rmse, 2)}
                    </TableCell>
                    <TableCell numeric>
                      {formatMetric(model.r2, 3)}
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>

          {sortedModels.some((m) => m.status === "placeholder") && (
            <Alert
              className="mt-4"
              description={'Models marked as "Placeholder" have no measured metrics and are excluded from ranking.'}
            />
          )}
        </CardContent>
      </Card>
    </div>
  )
}
