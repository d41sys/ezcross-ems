'use client'

import { Button, Text } from '@/components/ui'
import { SlidingHighlight } from '@/components/ui/internal/sliding-highlight'

export interface PromptListProps {
  prompts: readonly string[]
  onPick: (prompt: string) => void
  label: string
  disabled?: boolean
}

/** Questions the person can ask with one click. */
export function PromptList({ prompts, onPick, label, disabled }: PromptListProps) {
  return (
    <div className="relative isolate">
      <SlidingHighlight items="[data-slot=button]" className="rounded-md bg-(--surface-hover)" />
      <ul className="flex flex-col" aria-label={label}>
        {prompts.map(prompt => (
          <li key={prompt}>
            <Button
              type="button"
              variant="bare"
              size="bare"
              disabled={disabled}
              onClick={() => onPick(prompt)}
              title={prompt}
              className="flex h-8 w-full justify-start rounded-md px-2 font-normal text-(--text-soft) hover:text-(--text-default) active:scale-100 focus-visible:ring-inset focus-visible:ring-offset-0"
            >
              <Text as="span" variant="inherit" truncate>
                {prompt}
              </Text>
            </Button>
          </li>
        ))}
      </ul>
    </div>
  )
}
