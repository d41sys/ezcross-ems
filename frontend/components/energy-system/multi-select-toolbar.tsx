'use client'

import { BookTemplate, GitBranch, Grid3x3, AlignHorizontalSpaceAround } from 'lucide-react'
import { Button, Text, Separator } from '@/components/ui'

export type BulkAction = 'connect-chain' | 'arrange-grid' | 'distribute' | 'save-template'

interface MultiSelectToolbarProps {
  count: number
  onAction: (action: BulkAction) => void
}

export function MultiSelectToolbar({ count, onAction }: MultiSelectToolbarProps) {
  return (
    <div className="pointer-events-auto flex items-center gap-3 rounded-lg bg-(--surface-bg) px-4 py-2 shadow-float">
      <Text as="span" size="sm" weight="medium" mono className="whitespace-nowrap text-(--text-default)">
        {count} selected
      </Text>

      <Separator orientation="vertical" className="h-4" />

      <div className="flex items-center gap-1">
        <Button
          variant="ghost"
          size="sm"
          onClick={() => onAction('connect-chain')}
          className="h-auto gap-1.5 rounded-md px-2 py-1 font-normal text-(--text-soft) hover:text-(--text-default)"
          title="Connect in chain (left to right)"
        >
          <GitBranch size={13} className="opacity-60" />
          <Text as="span" size="sm">Chain</Text>
        </Button>

        <Button
          variant="ghost"
          size="sm"
          onClick={() => onAction('arrange-grid')}
          className="h-auto gap-1.5 rounded-md px-2 py-1 font-normal text-(--text-soft) hover:text-(--text-default)"
          title="Arrange in grid"
        >
          <Grid3x3 size={13} className="opacity-60" />
          <Text as="span" size="sm">Grid</Text>
        </Button>

        <Button
          variant="ghost"
          size="sm"
          onClick={() => onAction('distribute')}
          className="h-auto gap-1.5 rounded-md px-2 py-1 font-normal text-(--text-soft) hover:text-(--text-default)"
          title="Distribute evenly"
        >
          <AlignHorizontalSpaceAround size={13} className="opacity-60" />
          <Text as="span" size="sm">Distribute</Text>
        </Button>

        <Separator orientation="vertical" className="h-4" />

        <Button
          variant="ghost"
          size="sm"
          onClick={() => onAction('save-template')}
          className="h-auto gap-1.5 rounded-md px-2 py-1 font-normal text-(--text-soft) hover:text-(--text-default)"
          title="Save selection as template"
        >
          <BookTemplate size={13} className="opacity-60" />
          <Text as="span" size="sm">Save</Text>
        </Button>
      </div>
    </div>
  )
}
