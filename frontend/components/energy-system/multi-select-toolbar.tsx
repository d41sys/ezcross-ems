'use client'

import {
  Button,
  DistributeIcon,
  GridLayoutIcon,
  NetworkViewIcon,
  Separator,
  TemplatesWorkbenchIcon,
  Text,
} from '@/components/ui'

export type BulkAction = 'connect-chain' | 'arrange-grid' | 'distribute' | 'save-template'

interface MultiSelectToolbarProps {
  count: number
  onAction: (action: BulkAction) => void
}

export function MultiSelectToolbar({ count, onAction }: MultiSelectToolbarProps) {
  return (
    <div className="pointer-events-auto flex items-center gap-2.5 rounded-[10px] border border-(--border-default) bg-(--surface-bg) px-3 py-1.5 shadow-none">
      <Text as="span" size="xs" weight="medium" mono className="whitespace-nowrap text-(--text-default)">
        {count} selected
      </Text>

      <Separator orientation="vertical" className="h-3.5" />

      <div className="flex items-center gap-0.5">
        <Button
          variant="ghost"
          size="sm"
          onClick={() => onAction('connect-chain')}
          className="h-6 gap-1.5 rounded-[6px] px-2 font-normal text-(--text-soft) hover:text-(--text-default) [&_svg]:size-3.5"
          title="Connect in chain (left to right)"
        >
          <NetworkViewIcon aria-hidden="true" />
          <Text as="span" size="xs">Chain</Text>
        </Button>

        <Button
          variant="ghost"
          size="sm"
          onClick={() => onAction('arrange-grid')}
          className="h-6 gap-1.5 rounded-[6px] px-2 font-normal text-(--text-soft) hover:text-(--text-default) [&_svg]:size-3.5"
          title="Arrange in grid"
        >
          <GridLayoutIcon aria-hidden="true" />
          <Text as="span" size="xs">Grid</Text>
        </Button>

        <Button
          variant="ghost"
          size="sm"
          onClick={() => onAction('distribute')}
          className="h-6 gap-1.5 rounded-[6px] px-2 font-normal text-(--text-soft) hover:text-(--text-default) [&_svg]:size-3.5"
          title="Distribute evenly"
        >
          <DistributeIcon aria-hidden="true" />
          <Text as="span" size="xs">Distribute</Text>
        </Button>

        <Separator orientation="vertical" className="mx-1 h-3.5" />

        <Button
          variant="ghost"
          size="sm"
          onClick={() => onAction('save-template')}
          className="h-6 gap-1.5 rounded-[6px] px-2 font-normal text-(--text-soft) hover:text-(--text-default) [&_svg]:size-3.5"
          title="Save selection as template"
        >
          <TemplatesWorkbenchIcon aria-hidden="true" />
          <Text as="span" size="xs">Save</Text>
        </Button>
      </div>
    </div>
  )
}
