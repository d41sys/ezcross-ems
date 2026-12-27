'use client'

import type { ReactNode } from 'react'
import {
  Button,
  CheckWorkbenchIcon,
  ChevronDownIcon,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuScrollArea,
  DropdownMenuTrigger,
  ProviderMark,
  Text,
  type ModelProvider,
} from '@/components/ui'
import type { ReasoningLevel } from '@/lib/agent/generated/ezc-wire.js'
import { cn } from '@/lib/utils'
import { useAgent } from './agent-provider'

/** Host provider id → company mark. omp picks among many companies, so it has none. */
const MARKS: Partial<Record<string, ModelProvider>> = {
  codex: 'openai',
  openai: 'openai',
  'claude-code': 'anthropic',
  anthropic: 'anthropic',
  local: 'ollama',
}

interface ChoiceMenuProps {
  /** Heading of the menu, and the start of the trigger's accessible name. */
  label: string
  /** Says in the heading that a pick waits for the next message. */
  deferred: boolean
  choices: readonly ReasoningLevel[]
  selected: ReasoningLevel | undefined
  onSelect: (id: string) => void
  /** Content of the trigger. */
  children: ReactNode
  className?: string
  menuClassName: string
  side: 'top' | 'bottom'
  align: 'start' | 'end'
}

/** Quiet trigger with a menu that ticks the one choice in use. */
function ChoiceMenu({ label, deferred, choices, selected, onSelect, children, className, menuClassName, side, align }: ChoiceMenuProps) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-label={`${label}: ${selected?.name ?? 'Default'}`}
          className={cn(
            'group min-w-0 gap-1.5 px-2 font-medium data-[state=open]:bg-(--interactive-ghost-hover) data-[state=open]:text-(--text-default)',
            className,
          )}
        >
          {children}
          <ChevronDownIcon
            aria-hidden="true"
            className="size-3! text-(--text-muted) transition-transform duration-150 ease-(--ease-out-soft) group-data-[state=open]:rotate-180 motion-reduce:transition-none"
          />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align={align}
        side={side}
        sideOffset={8}
        className={cn('max-h-(--radix-dropdown-menu-content-available-height) max-w-[calc(100vw-1.5rem)]', menuClassName)}
      >
        <DropdownMenuLabel>{deferred ? `${label} for the next message` : label}</DropdownMenuLabel>
        <DropdownMenuScrollArea className="max-h-104">
          {choices.map(choice => (
            <DropdownMenuItem
              key={choice.id}
              role="menuitemradio"
              aria-checked={choice.id === selected?.id}
              onSelect={() => onSelect(choice.id)}
              className="justify-between gap-2.5 py-1.5"
            >
              <span className="flex min-w-0 flex-col">
                <span className={cn('truncate text-xs font-medium', choice.id === selected?.id && 'text-(--accent-text)')}>
                  {choice.name}
                </span>
                {choice.description ? (
                  <span className="whitespace-normal text-[11px] leading-snug text-(--text-muted)">{choice.description}</span>
                ) : null}
              </span>
              {choice.id === selected?.id ? <CheckWorkbenchIcon className="text-(--accent-text)!" aria-hidden="true" /> : null}
            </DropdownMenuItem>
          ))}
        </DropdownMenuScrollArea>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

export interface AgentModelPickerProps {
  /** Look of both triggers; each composer has its own control height and shape. */
  className?: string
  side?: 'top' | 'bottom'
  /** Edge of the trigger the menus line up with: the side of the composer the picker stands on. */
  align?: 'start' | 'end'
}

/**
 * Model and effort of the agent side by side, from the list the host reports. Until there is a list
 * (not signed in, still loading, or a host with one fixed model) it only names the model.
 */
export function AgentModelPicker({ className, side = 'bottom', align = 'start' }: AgentModelPickerProps) {
  const { model, setModel, working } = useAgent()
  if (!model) return null

  const mark = MARKS[model.provider]
  const name = (
    <>
      {mark ? <ProviderMark provider={mark} className="size-3.5" /> : null}
      <span className="truncate">{model.name}</span>
    </>
  )

  if (model.options.length === 0) {
    return (
      <Text as="div" variant="caption" className={cn('pointer-events-none flex min-w-0 items-center gap-1.5 px-2', className)}>
        {name}
      </Text>
    )
  }

  const levels = model.options.find(option => option.id === model.id)?.levels ?? []
  const level = levels.find(candidate => candidate.id === model.level)
  return (
    <div className="flex min-w-0 items-center gap-1">
      <ChoiceMenu
        label="Model"
        deferred={working}
        choices={model.options}
        selected={model}
        onSelect={id => void setModel(id)}
        className={className}
        menuClassName="w-72"
        side={side}
        align={align}
      >
        {name}
      </ChoiceMenu>
      {levels.length > 0 ? (
        <ChoiceMenu
          label="Effort"
          deferred={working}
          choices={levels}
          selected={level}
          onSelect={id => void setModel(model.id, id)}
          className={cn('shrink-0', className)}
          menuClassName="w-64"
          side={side}
          align={align}
        >
          {level ? `${level.name} effort` : 'Effort'}
        </ChoiceMenu>
      ) : null}
    </div>
  )
}
