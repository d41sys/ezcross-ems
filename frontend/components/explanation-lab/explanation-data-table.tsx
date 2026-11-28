'use client'

import type { ExplanationBlock } from '@/types/explanation-artifact'
import { EmptyState, Table, TableBody, TableCell, TableHead, TableHeader, TableRow, Text } from '@/components/ui'

interface ExplanationDataTableProps {
  blocks: ExplanationBlock[]
}

export function ExplanationDataTable({ blocks }: ExplanationDataTableProps) {
  if (blocks.length === 0) {
    return (
      <EmptyState
        variant="dashed"
        size="compact"
        title="No explanation blocks"
        description="No computed explanation blocks were found for this artifact."
      />
    )
  }

  return (
    <Table framed>
      <TableHeader>
        <TableRow>
          <TableHead>Block</TableHead>
          <TableHead>Kind</TableHead>
          <TableHead>Method</TableHead>
          <TableHead>Target</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {blocks.map(block => (
          <TableRow key={block.block_id}>
            <TableCell><Text as="span" mono>{block.block_id}</Text></TableCell>
            <TableCell>{block.kind}</TableCell>
            <TableCell>{block.method}</TableCell>
            <TableCell>
              <Text mono size="xs" tone="soft">{block.target}</Text>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}
