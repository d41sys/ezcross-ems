'use client'

import { useRef, useState } from 'react'
import { ChevronDown, SlidersHorizontal } from 'lucide-react'
import type { InputCard } from '@/types/agent'
import {
  Button,
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuTrigger,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Text,
} from '@/components/ui'
import { SlidingHighlight } from '@/components/ui/internal/sliding-highlight'
import { cn } from '@/lib/utils'
import { AgentBlock, AgentStatusGlyph, type AgentStatusTone } from './agent-primitives'

interface InputFieldOption {
  value: string
  label: string
}

/** Allowed values per input field (e.g. environments, algorithms, KPIs), keyed by `InputCard.field`. */
export type InputFieldOptions = Partial<Record<string, InputFieldOption[]>>

/**
 * Fields with a fixed domain: `service` from the plan schema (backend
 * `PlanPayload`); `price_signal` is the price series dispatch optimises
 * against — the backend stores it as a free `InputCard` value, so the choices
 * (market sources as snake_case ids) are defined here.
 */
const SCHEMA_OPTIONS: InputFieldOptions = {
  service: [
    { value: 'forecasting', label: 'Forecasting' },
    { value: 'optimisation', label: 'Optimisation' },
  ],
  price_signal: [
    { value: 'day_ahead', label: 'Day-ahead (EPEX)' },
    { value: 'intraday', label: 'Intraday (EPEX)' },
    { value: 'imbalance', label: 'Imbalance' },
    { value: 'time_of_use', label: 'Time-of-use tariff' },
    { value: 'fixed', label: 'Fixed tariff' },
  ],
}

/** Unit of a numeric field, from its snake_case suffix (`grid_limit_kw` → kW). */
const UNIT_SUFFIX: Record<string, string> = {
  kw: 'kW',
  kwh: 'kWh',
  mw: 'MW',
  mwh: 'MWh',
  kwp: 'kWp',
  c: '°C',
  pct: '%',
  eur: '€',
  days: 'd',
  hours: 'h',
  s: 's',
}

interface StructuredInputCardsProps {
  cards: InputCard[]
  /** Omit for a read-only copy (transcript history); values render as plain text. */
  onCardUpdate?: (field: string, value: unknown) => void
  /** Options for fields without a schema domain (loaded by the caller); fields with none stay free text. */
  fieldOptions?: InputFieldOptions
}

const STATUS_CONFIG = {
  confirmed: { tone: 'done', text: 'text-(--success-foreground)', label: 'Confirmed' },
  proposed: { tone: 'pending', text: 'text-(--text-muted)', label: 'Proposed' },
  invalid: { tone: 'failed', text: 'text-(--danger-foreground)', label: 'Invalid' },
  unavailable: { tone: 'warning', text: 'text-(--warning-foreground)', label: 'Unavailable' },
} as const satisfies Record<InputCard['status'], { tone: AgentStatusTone; text: string; label: string }>

/** Checklist cell (Codex plan grammar): one row per extracted input, value editable in place. */
export function StructuredInputCards({ cards, onCardUpdate, fieldOptions }: StructuredInputCardsProps) {
  if (cards.length === 0) return null

  const confirmed = cards.filter(c => c.status === 'confirmed').length

  return (
    <AgentBlock
      title="Inputs"
      icon={<SlidersHorizontal />}
      meta={
        <Text as="span" variant="caption" className="whitespace-nowrap">
          <Text as="span" mono tone="default">
            {confirmed}/{cards.length}
          </Text>{' '}
          confirmed
        </Text>
      }
    >
      <div className="relative isolate py-1.5">
        <SlidingHighlight items="[data-quiet-trigger]" className="rounded-md bg-(--surface-hover)" />
        <ul className="flex flex-col" aria-label="Experiment inputs">
          {cards.map(card => (
            <InputCardItem
              key={card.field}
              card={card}
              options={fieldOptions?.[card.field] ?? SCHEMA_OPTIONS[card.field]}
              onUpdate={onCardUpdate}
            />
          ))}
        </ul>
      </div>
    </AgentBlock>
  )
}

function InputCardItem({
  card,
  options,
  onUpdate,
}: {
  card: InputCard
  options: InputFieldOption[] | undefined
  onUpdate: ((field: string, value: unknown) => void) | undefined
}) {
  const config = STATUS_CONFIG[card.status]

  return (
    <li className="flex flex-col gap-0.5 px-3 py-0.5" aria-label={`${card.field} input`}>
      <div className="flex min-h-9 items-center gap-2.5">
        <AgentStatusGlyph tone={config.tone} />
        <Text as="span" size="xs" mono tone="muted" truncate title={card.field} className="w-28 shrink-0">
          {card.field}
        </Text>
        <div className="min-w-0 flex-1">
          {!onUpdate ? (
            <Text as="span" size="sm" tone="default" truncate className="block px-2">
              {readOnlyDisplay(card)}
            </Text>
          ) : options && options.length > 0 ? (
            Array.isArray(card.value) ? (
              <MultiOptionEditor card={card} options={options} onUpdate={onUpdate} />
            ) : (
              <OptionEditor card={card} options={options} onUpdate={onUpdate} />
            )
          ) : (
            <InlineEditor card={card} onUpdate={onUpdate} />
          )}
        </div>
        <Text as="span" className={cn('shrink-0 whitespace-nowrap text-eyebrow-sm', config.text)}>
          {config.label}
        </Text>
      </div>
      {card.error && (
        <Text variant="caption" tone="danger" className="pb-1 pl-5">
          {card.error}
        </Text>
      )}
    </li>
  )
}

function readOnlyDisplay(card: InputCard): string {
  if (card.label) return card.label
  if (card.value === null || card.value === undefined || card.value === '') return '—'
  return Array.isArray(card.value) ? card.value.map(String).join(', ') : String(card.value)
}

/** Value triggers paint no hover fill: one box glides between them (see StructuredInputCards). */
const QUIET_TRIGGER =
  'h-8 w-full min-w-0 justify-between gap-2 rounded-md border-transparent bg-transparent px-2 font-normal shadow-none'

/** Single-choice field: the value is a quiet Select trigger; picking an option commits it. */
function OptionEditor({ card, options, onUpdate }: { card: InputCard; options: InputFieldOption[]; onUpdate: (field: string, value: unknown) => void }) {
  const current = card.value === null || card.value === undefined ? '' : String(card.value)
  // Keep an off-list current value selectable so the trigger never renders blank.
  const items = current && !options.some(o => o.value === current) ? [{ value: current, label: card.label ?? current }, ...options] : options

  return (
    <Select
      value={current || undefined}
      onValueChange={next => {
        if (next !== current) onUpdate(card.field, next)
      }}
    >
      <SelectTrigger data-quiet-trigger="" aria-label={`Edit ${card.field}`} className={QUIET_TRIGGER}>
        <SelectValue placeholder="—" />
      </SelectTrigger>
      <SelectContent>
        {items.map(option => (
          <SelectItem key={option.value} value={option.value}>
            {option.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

/** List field (algorithms, KPIs): a checkbox drop-down; the selection commits when the menu closes. */
function MultiOptionEditor({ card, options, onUpdate }: { card: InputCard; options: InputFieldOption[]; onUpdate: (field: string, value: unknown) => void }) {
  const current = Array.isArray(card.value) ? card.value.map(String) : []
  const [selected, setSelected] = useState<string[]>(current)
  const items = [...options, ...current.filter(v => !options.some(o => o.value === v)).map(v => ({ value: v, label: v }))]
  const display = current.map(v => items.find(o => o.value === v)?.label ?? v).join(', ') || '—'

  return (
    <DropdownMenu
      onOpenChange={open => {
        if (open) {
          setSelected(current)
          return
        }
        const changed = selected.length !== current.length || selected.some(v => !current.includes(v))
        if (changed) onUpdate(card.field, selected)
      }}
    >
      <DropdownMenuTrigger asChild>
        <Button type="button" variant="bare" size="bare" data-quiet-trigger="" aria-label={`Edit ${card.field}: ${display}`} className={cn(QUIET_TRIGGER, 'flex border text-sm')}>
          <Text as="span" tone="default" truncate>
            {display}
          </Text>
          <ChevronDown className="size-4 text-(--text-muted)" aria-hidden="true" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="min-w-48">
        {items.map(option => (
          <DropdownMenuCheckboxItem
            key={option.value}
            checked={selected.includes(option.value)}
            onCheckedChange={checked =>
              setSelected(prev => (checked ? [...prev, option.value] : prev.filter(v => v !== option.value)))
            }
            onSelect={e => e.preventDefault()}
          >
            {option.label}
          </DropdownMenuCheckboxItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/** Free field: click to edit; numbers get a number Input with the field's unit. */
function InlineEditor({ card, onUpdate }: { card: InputCard; onUpdate: (field: string, value: unknown) => void }) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  // Enter/Escape end the edit; the blur fired by unmounting must not commit again.
  const settled = useRef(false)

  const unit = UNIT_SUFFIX[card.field.split('_').at(-1) ?? '']
  const raw = card.value === null || card.value === undefined ? '' : String(card.value)
  const numeric = typeof card.value === 'number' || (unit !== undefined && raw !== '' && Number.isFinite(Number(raw)))
  const display = card.label ?? (raw === '' ? '—' : raw)

  const commit = () => {
    if (settled.current) return
    settled.current = true
    setEditing(false)
    if (draft === raw) return
    onUpdate(card.field, numeric && draft !== '' ? Number(draft) : draft)
  }

  if (!editing) {
    return (
      <Button
        type="button"
        variant="bare"
        size="bare"
        data-quiet-trigger=""
        onClick={() => {
          settled.current = false
          setDraft(raw)
          setEditing(true)
        }}
        aria-label={`Edit ${card.field}: ${display}`}
        className={cn(QUIET_TRIGGER, 'flex border')}
      >
        <Text as="span" size="sm" tone="default" truncate>
          {display}
        </Text>
      </Button>
    )
  }

  return (
    <form
      onSubmit={e => {
        e.preventDefault()
        commit()
      }}
      // Stepper buttons live inside the form: only commit when focus leaves it.
      onBlur={e => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) commit()
      }}
      onKeyDown={e => {
        if (e.key === 'Escape') {
          settled.current = true
          setEditing(false)
        } else if (e.key === 'Enter' && e.target instanceof HTMLInputElement) {
          // Number inputs next to stepper buttons don't submit implicitly everywhere.
          e.preventDefault()
          commit()
        }
      }}
    >
      {numeric ? (
        <Input
          autoFocus
          type="number"
          stepper
          unit={unit}
          inputSize="sm"
          value={draft}
          onChange={e => setDraft(e.target.value)}
          aria-label={`Edit ${card.field}`}
        />
      ) : (
        <Input
          autoFocus
          inputSize="sm"
          value={draft}
          onChange={e => setDraft(e.target.value)}
          aria-label={`Edit ${card.field}`}
          className="h-8"
        />
      )}
    </form>
  )
}
