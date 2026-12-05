'use client'

import { useMemo } from 'react'
import { ArrowRight, ArrowDown } from '@/components/ui/solar-icons'
import {
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'
import { cn } from '@/lib/utils'

export interface ParameterComparison {
  parameter: string
  values: Record<string, number | string>
  unit?: string
}

interface ParameterDiffViewProps {
  parameters: ParameterComparison[]
  algorithms: string[]
  title?: string
}

function formatValue(value: number | string, unit?: string): string {
  if (typeof value === 'number') {
    const formatted = value < 1 ? value.toFixed(3) : value < 100 ? value.toFixed(2) : value.toFixed(0)
    return unit ? `${formatted} ${unit}` : formatted
  }
  return `${value}${unit ? ` ${unit}` : ''}`
}

export function ParameterDiffView({
  parameters,
  algorithms,
  title = 'Parameter comparison',
}: ParameterDiffViewProps) {
  const { uniqueValues, hasDifferences } = useMemo(() => {
    const uniqueValues = new Map<string, Set<string>>()
    let hasDifferences = false

    parameters.forEach((param) => {
      const vals = new Set<string>()
      algorithms.forEach((algo) => {
        const val = param.values[algo]
        vals.add(String(val ?? '-'))
      })
      uniqueValues.set(param.parameter, vals)
      if (vals.size > 1) hasDifferences = true
    })

    return { uniqueValues, hasDifferences }
  }, [parameters, algorithms])

  return (
    <Card>
      <CardHeader className="pb-2">
        <div className="flex items-center justify-between">
          <CardTitle className="text-sm font-medium text-(--text-soft)">
            {title}
          </CardTitle>
          {hasDifferences && (
            <Badge variant="warning" size="sm">
              <Text as="span" mono className="text-numeric">
                {parameters.filter((p) => (uniqueValues.get(p.parameter)?.size ?? 0) > 1).length}
              </Text>{' '}
              differences
            </Badge>
          )}
        </div>
      </CardHeader>
      <CardContent>
        <Table aria-label={title}>
          <TableHeader>
            <TableRow>
              <TableHead className="w-[40%]">Parameter</TableHead>
              {algorithms.map((algo) => (
                <TableHead key={algo} className="text-right">
                  {algo.toUpperCase()}
                </TableHead>
              ))}
              <TableHead className="w-10 text-center">
                <Text as="span" className="sr-only">Differs</Text>
                <ArrowDown className="h-4 w-4 mx-auto" aria-hidden="true" />
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {parameters.map((param) => {
              const hasDiff = (uniqueValues.get(param.parameter)?.size ?? 0) > 1
              return (
                <TableRow
                  key={param.parameter}
                  className={cn('border-(--border-subtle)', hasDiff && 'bg-(--surface-subtle)')}
                  aria-label={hasDiff ? `${param.parameter} differs between algorithms` : param.parameter}
                >
                  <TableCell className="text-numeric">
                    {param.parameter}
                    {hasDiff && (
                      <Text as="span" tone="warning" className="ml-2">*</Text>
                    )}
                  </TableCell>
                  {algorithms.map((algo) => {
                    const value = param.values[algo]
                    return (
                      <TableCell
                        key={algo}
                        className="text-right text-numeric"
                      >
                        {value !== undefined ? (
                          formatValue(value, param.unit)
                        ) : (
                          <Text as="span" tone="soft">-</Text>
                        )}
                      </TableCell>
                    )
                  })}
                  <TableCell className="text-center">
                    {hasDiff && (
                      <ArrowRight className="h-3 w-3 text-(--warning-solid) mx-auto" />
                    )}
                  </TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
        {hasDifferences && (
          <Text size="sm" tone="soft" className="mt-2">
            Parameters marked with <Text as="span" tone="warning">*</Text> differ between algorithms
          </Text>
        )}
      </CardContent>
    </Card>
  )
}
