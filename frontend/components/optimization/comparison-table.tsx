'use client'

import { useState } from 'react'
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'
import {
  ArrowUpDown,
  ArrowUp,
  ArrowDown,
  Check,
  AlertTriangle,
  Clock,
  Trophy,
  ListOrdered,
} from '@/components/ui/solar-icons'
import type { AlgorithmResult } from '@/lib/api/algorithm-comparison'
import { cn } from '@/lib/utils'

interface ComparisonTableProps {
  results: AlgorithmResult[]
  onSelectAlgorithm?: (algorithm: string) => void
  selectedAlgorithms?: Set<string>
  showRank?: boolean
}

type SortKey = 'rank' | 'cost_eur' | 'solve_time_s' | 'violations'
type SortDirection = 'asc' | 'desc'

const EPSILON = 1e-9

function defaultBaselineName(results: AlgorithmResult[]): string | null {
  const ruleBased = results.find(
    (r) => /rule.?based/i.test(r.name) && r.cost_eur != null && Number.isFinite(r.cost_eur),
  )
  if (ruleBased) return ruleBased.name
  const firstWithCost = results.find((r) => r.cost_eur != null && Number.isFinite(r.cost_eur))
  return firstWithCost?.name ?? null
}

function formatCostDelta(
  cost: number,
  baselineCost: number,
): { formatted: string; tone: 'success' | 'danger' | 'muted' } {
  const diff = cost - baselineCost
  const hasNonZeroBaseline = Math.abs(baselineCost) > EPSILON
  if (Math.abs(diff) < EPSILON) {
    return {
      formatted: hasNonZeroBaseline ? '€0.00 (0.0%)' : '€0.00',
      tone: 'muted',
    }
  }
  const pct = hasNonZeroBaseline ? (diff / Math.abs(baselineCost)) * 100 : null
  const sign = diff > 0 ? '+' : '−'
  const tone: 'success' | 'danger' = diff < 0 ? 'success' : 'danger'
  if (pct != null && Number.isFinite(pct)) {
    const pctSign = pct > 0 ? '+' : '−'
    return {
      formatted: `${sign}€${Math.abs(diff).toFixed(2)} (${pctSign}${Math.abs(pct).toFixed(1)}%)`,
      tone,
    }
  }
  return {
    formatted: `${sign}€${Math.abs(diff).toFixed(2)}`,
    tone,
  }
}

export function ComparisonTable({
  results,
  onSelectAlgorithm,
  selectedAlgorithms = new Set(),
  showRank = true,
}: ComparisonTableProps) {
  const [sortKey, setSortKey] = useState<SortKey>('rank')
  const [sortDir, setSortDir] = useState<SortDirection>('asc')
  const [baselineOverride, setBaselineOverride] = useState<string | null>(null)

  const effectiveBaselineName =
    baselineOverride != null &&
    results.some((r) => r.name === baselineOverride && r.cost_eur != null && Number.isFinite(r.cost_eur))
      ? baselineOverride
      : defaultBaselineName(results)
  const baselineResult =
    effectiveBaselineName != null ? (results.find((r) => r.name === effectiveBaselineName) ?? null) : null

  const sortedResults = [...results].sort((a, b) => {
    let aVal: number | null = null
    let bVal: number | null = null

    switch (sortKey) {
      case 'rank':
        aVal = a.rank ?? 999
        bVal = b.rank ?? 999
        break
      case 'cost_eur':
        aVal = a.cost_eur ?? 999999
        bVal = b.cost_eur ?? 999999
        break
      case 'solve_time_s':
        aVal = a.solve_time_s ?? 999999
        bVal = b.solve_time_s ?? 999999
        break
      case 'violations':
        aVal = a.violations ?? 999
        bVal = b.violations ?? 999
        break
    }

    if (aVal === null && bVal === null) return 0
    if (aVal === null) return 1
    if (bVal === null) return -1

    return sortDir === 'asc' ? aVal - bVal : bVal - aVal
  })

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir(sortDir === 'asc' ? 'desc' : 'asc')
    } else {
      setSortKey(key)
      setSortDir('asc')
    }
  }

  function renderSortIcon(column: SortKey) {
    if (sortKey !== column) {
      return <ArrowUpDown className="h-3.5 w-3.5 opacity-40" aria-hidden="true" />
    }
    return sortDir === 'asc' ? (
      <ArrowUp className="h-3.5 w-3.5 text-(--text-default)" aria-hidden="true" />
    ) : (
      <ArrowDown className="h-3.5 w-3.5 text-(--text-default)" aria-hidden="true" />
    )
  }

  const bestCost = Math.min(...results.filter((r) => r.cost_eur != null).map((r) => r.cost_eur!))
  const bestTime = Math.min(...results.filter((r) => r.solve_time_s != null).map((r) => r.solve_time_s!))

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="flex items-center gap-2">
            Algorithm comparison results
            {results.length > 0 && (
              <Badge variant="neutral">
                <Text as="span" mono className="text-numeric">{results.length}</Text> algorithms
              </Badge>
            )}
          </CardTitle>
          {baselineResult && (
            <Text size="xs" tone="muted">
              Baseline: {baselineResult.name.replace('_', ' ')}
            </Text>
          )}
        </div>
      </CardHeader>
      <CardContent>
        <Table framed aria-label="Algorithm comparison results">
          <TableHeader>
            <TableRow>
              <TableHead className="w-[50px]">
                <Text as="span" className="sr-only">Select</Text>
              </TableHead>
              {showRank && (
                <TableHead
                  className="w-[60px] cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                  onClick={() => handleSort('rank')}
                  tabIndex={0}
                  onKeyDown={(e) => e.key === 'Enter' && handleSort('rank')}
                  aria-label="Sort by rank"
                  aria-sort={sortKey === 'rank' ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none'}
                >
                  <div className="flex items-center gap-1">
                    Rank
                    {renderSortIcon('rank')}
                  </div>
                </TableHead>
              )}
              <TableHead>Algorithm</TableHead>
              <TableHead>Status</TableHead>
              <TableHead
                className="cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                onClick={() => handleSort('cost_eur')}
                tabIndex={0}
                onKeyDown={(e) => e.key === 'Enter' && handleSort('cost_eur')}
                aria-label="Sort by cost"
                aria-sort={sortKey === 'cost_eur' ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none'}
              >
                <div className="flex items-center gap-1">
                  Cost (€)
                  {renderSortIcon('cost_eur')}
                </div>
              </TableHead>
              <TableHead numeric>Δ vs baseline</TableHead>
              <TableHead
                className="cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                onClick={() => handleSort('solve_time_s')}
                tabIndex={0}
                onKeyDown={(e) => e.key === 'Enter' && handleSort('solve_time_s')}
                aria-label="Sort by runtime"
                aria-sort={sortKey === 'solve_time_s' ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none'}
              >
                <div className="flex items-center gap-1">
                  Runtime (s)
                  {renderSortIcon('solve_time_s')}
                </div>
              </TableHead>
              <TableHead
                className="cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                onClick={() => handleSort('violations')}
                tabIndex={0}
                onKeyDown={(e) => e.key === 'Enter' && handleSort('violations')}
                aria-label="Sort by violations"
                aria-sort={sortKey === 'violations' ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none'}
              >
                <div className="flex items-center gap-1">
                  Violations
                  {renderSortIcon('violations')}
                </div>
              </TableHead>
              <TableHead>Self-consumption</TableHead>
              <TableHead>Self-sufficiency</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {sortedResults.map((result) => {
              const isSelected = selectedAlgorithms.has(result.name)
              const isBestCost = result.cost_eur === bestCost && result.cost_eur != null
              const isBestTime = result.solve_time_s === bestTime && result.solve_time_s != null
              const isBaseline = baselineResult != null && result.name === baselineResult.name
              const costDelta =
                !isBaseline &&
                baselineResult?.cost_eur != null &&
                Number.isFinite(baselineResult.cost_eur) &&
                result.cost_eur != null &&
                Number.isFinite(result.cost_eur)
                  ? formatCostDelta(result.cost_eur, baselineResult.cost_eur)
                  : null

              return (
                <TableRow
                  key={result.name}
                  className={isSelected ? 'bg-(--interactive-selected-bg)' : undefined}
                >
                  <TableCell className="w-11">
                    {onSelectAlgorithm && (
                      <Button
                        variant={isSelected ? 'default' : 'outline'}
                        size="icon-sm"
                        className="size-7 rounded-[6px]"
                        onClick={() => onSelectAlgorithm(result.name)}
                        aria-label={isSelected ? `Deselect ${result.name}` : `Select ${result.name}`}
                        aria-pressed={isSelected}
                      >
                        <Check
                          aria-hidden="true"
                          className={cn(
                            'size-3.5 transition-[opacity,transform] duration-150 motion-reduce:transition-none',
                            isSelected ? 'scale-100 opacity-100' : 'scale-75 opacity-0',
                          )}
                        />
                      </Button>
                    )}
                  </TableCell>
                  {showRank && (
                    <TableCell>
                      {result.rank != null ? (
                        <Badge variant={result.rank === 1 ? 'success' : 'neutral'}>
                          <Text as="span" mono className="text-numeric">#{result.rank}</Text>
                        </Badge>
                      ) : (
                        '-'
                      )}
                    </TableCell>
                  )}
                  <TableCell>
                    {result.name.replace('_', ' ')}
                  </TableCell>
                  <TableCell>
                    <Badge status={result.status}>
                      {result.status ? result.status.charAt(0).toUpperCase() + result.status.slice(1) : ''}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-numeric">
                    <div className="flex items-center gap-2">
                      {result.cost_eur != null ? (
                        <>
                          {isBestCost && <Trophy className="h-4 w-4 text-(--warning-solid)" aria-hidden="true" />}
                          €{result.cost_eur.toFixed(2)}
                        </>
                      ) : (
                        '-'
                      )}
                    </div>
                  </TableCell>
                  <TableCell numeric>
                    {isBaseline ? (
                      <Badge variant="neutral" size="sm">
                        Baseline
                      </Badge>
                    ) : costDelta ? (
                      <div className="flex items-center justify-end gap-1.5">
                        <Text
                          as="span"
                          mono
                          size="xs"
                          tone={costDelta.tone}
                          data-testid={`cost-delta-${result.name}`}
                        >
                          {costDelta.formatted}
                        </Text>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          className="h-5 px-1.5 text-2xs font-normal"
                          onClick={() => setBaselineOverride(result.name)}
                          aria-label={`Set baseline: ${result.name.replace('_', ' ')}`}
                        >
                          Set baseline
                        </Button>
                      </div>
                    ) : (
                      '-'
                    )}
                  </TableCell>
                  <TableCell className="text-numeric">
                    <div className="flex items-center gap-2">
                      {result.solve_time_s != null ? (
                        <>
                          {isBestTime && <Clock className="h-4 w-4 text-(--info-solid)" aria-hidden="true" />}
                          {result.solve_time_s.toFixed(2)}s
                        </>
                      ) : (
                        '-'
                      )}
                    </div>
                  </TableCell>
                  <TableCell className="text-numeric">
                    {result.violations != null ? (
                      <div className="flex items-center gap-1">
                        {result.violations === 0 ? (
                          <Check className="h-4 w-4 text-(--success-solid)" aria-hidden="true" />
                        ) : (
                          <AlertTriangle className="h-4 w-4 text-(--warning-solid)" aria-hidden="true" />
                        )}
                        {result.violations}
                      </div>
                    ) : (
                      '-'
                    )}
                  </TableCell>
                  <TableCell className="text-numeric">
                    {result.self_consumption_pct != null
                      ? `${result.self_consumption_pct.toFixed(1)}%`
                      : '-'}
                  </TableCell>
                  <TableCell className="text-numeric">
                    {result.self_sufficiency_pct != null
                      ? `${result.self_sufficiency_pct.toFixed(1)}%`
                      : '-'}
                  </TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>

        {results.length === 0 && (
          <EmptyState
            size="compact"
            icon={<ListOrdered />}
            title="No results to display"
            description="Run algorithms to compare."
          />
        )}
      </CardContent>
    </Card>
  )
}
