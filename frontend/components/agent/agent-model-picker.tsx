'use client'

import {
  Button,
  CheckWorkbenchIcon,
  ChevronDownIcon,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuPortal,
  DropdownMenuScrollArea,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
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

interface ChoiceProps {
  choice: ReasoningLevel
  selected: boolean
  onSelect: () => void
}

function Choice({ choice, selected, onSelect }: ChoiceProps) {
  return (
    <DropdownMenuItem role="menuitemradio" aria-checked={selected} onSelect={onSelect} className="justify-between gap-2.5 py-1.5">
      <span className="flex min-w-0 flex-col">
        <span className={cn('truncate text-xs font-medium', selected && 'text-(--accent-text)')}>{choice.name}</span>
        {choice.description ? (
          <span className="whitespace-normal text-[11px] leading-snug text-(--text-muted)">{choice.description}</span>
        ) : null}
      </span>
      {selected ? <CheckWorkbenchIcon className="text-(--accent-text)!" aria-hidden="true" /> : null}
    </DropdownMenuItem>
  )
}

export interface AgentModelPickerProps {
  /** Look of the trigger; each composer has its own control height and shape. */
  className?: string
  side?: 'top' | 'bottom'
}

/**
 * Model and reasoning level of the agent, from the list the host reports. Until there is a list
 * (not signed in, still loading, or a host with one fixed model) it only names the model.
 */
export function AgentModelPicker({ className, side = 'bottom' }: AgentModelPickerProps) {
  const { model, setModel, working } = useAgent()
  if (!model) return null

  const option = model.options.find(candidate => candidate.id === model.id)
  const levels = option?.levels ?? []
  const level = levels.find(candidate => candidate.id === model.level)
  const mark = MARKS[model.provider]
  const label = (
    <>
      {mark ? <ProviderMark provider={mark} className="size-3" /> : null}
      <span className="truncate">{model.name}</span>
      {level ? <span className="shrink-0 font-normal text-(--text-muted)">{level.name}</span> : null}
    </>
  )

  if (model.options.length === 0) {
    return (
      <Text as="div" variant="caption" className={cn('pointer-events-none flex min-w-0 items-center gap-1.5 px-2.5', className)}>
        {label}
      </Text>
    )
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-label={`Model: ${model.name}${level ? `, ${level.name} reasoning` : ''}`}
          className={cn('group min-w-0 gap-1.5 px-2.5 text-xs font-medium text-(--text-soft)', className)}
        >
          {label}
          <ChevronDownIcon
            aria-hidden="true"
            className="size-3! shrink-0 text-(--text-muted) transition-transform duration-150 ease-[cubic-bezier(0.16,1,0.3,1)] group-data-[state=open]:rotate-180 motion-reduce:transition-none"
          />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="end"
        side={side}
        sideOffset={6}
        className="max-h-(--radix-dropdown-menu-content-available-height) w-80"
      >
        <DropdownMenuLabel>{working ? 'Model for the next message' : 'Model'}</DropdownMenuLabel>
        <DropdownMenuScrollArea className="max-h-104">
          {model.options.map(candidate => (
            <Choice
              key={candidate.id}
              choice={candidate}
              selected={candidate.id === model.id}
              onSelect={() => void setModel(candidate.id)}
            />
          ))}
        </DropdownMenuScrollArea>
        {levels.length > 0 ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuSub>
              <DropdownMenuSubTrigger className="text-xs">
                <span className="flex-1 font-medium">Reasoning</span>
                <span className="text-(--text-muted)">{level?.name ?? 'Default'}</span>
              </DropdownMenuSubTrigger>
              <DropdownMenuPortal>
                <DropdownMenuSubContent className="w-72">
                  {levels.map(candidate => (
                    <Choice
                      key={candidate.id}
                      choice={candidate}
                      selected={candidate.id === model.level}
                      onSelect={() => void setModel(model.id, candidate.id)}
                    />
                  ))}
                </DropdownMenuSubContent>
              </DropdownMenuPortal>
            </DropdownMenuSub>
          </>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
