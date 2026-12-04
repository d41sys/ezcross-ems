'use client'

import { BatteryCharging, Flame, Heater, SolarPanel, Zap } from '@/components/ui/solar-icons'
import { Badge, Input, FieldLabel, Switch, Text } from '@/components/ui'
import { cn } from '@/lib/utils'
import type { EnergyNodeKind } from './types'

interface NodeState {
  enabled: boolean
  capacity_kw: number
  efficiency: number
  storage_kwh: number
}

interface AssetCardConfig {
  id: string
  kind: EnergyNodeKind
  label: string
  icon: React.ReactNode
  accentColor: string        // Tailwind bg class (literal token class)
  accentText: string         // Tailwind text class (literal token class)
  accentBorder: string       // Tailwind border class (literal token class)
  fields: FieldDef[]
  toggleable: boolean
}

interface FieldDef {
  key: keyof NodeState
  label: string
  unit: string
  min: number
  max: number
  step: number
}

interface AssetCardsProps {
  topology: { hasPv: boolean; hasBess: boolean; hasHeatPump: boolean; hasBoiler: boolean }
  nodeStates: Record<string, NodeState>
  selectedNodeId: string | null
  onToggle: (id: string) => void
  onChange: (id: string, patch: Partial<NodeState>) => void
  onSelect: (id: string) => void
}

// ── Card configs ───────────────────────────────────────────────────────────────
function getCards(topology: AssetCardsProps['topology']): AssetCardConfig[] {
  const cards: AssetCardConfig[] = [
    {
      id: 'grid',
      kind: 'gridNode',
      label: 'Electricity grid',
      icon: <Zap className="size-4" strokeWidth={1.8} />,
      accentColor: 'bg-(--node-grid)',
      accentText: 'text-(--text-soft)',
      accentBorder: 'border-(--border-subtle)',
      toggleable: false,
      fields: [],
    },
  ]

  if (topology.hasPv) {
    cards.push({
      id: 'pv',
      kind: 'pvNode',
      label: 'Solar PV',
      icon: <SolarPanel className="size-4" strokeWidth={1.8} />,
      accentColor: 'bg-(--node-pv)',
      accentText: 'text-(--warning-foreground)',
      accentBorder: 'border-(--node-pv)',
      toggleable: true,
      fields: [
        { key: 'capacity_kw', label: 'Peak power', unit: 'kWp', min: 1, max: 5000, step: 1 },
      ],
    })
  }

  if (topology.hasBess) {
    cards.push({
      id: 'bess',
      kind: 'bessNode',
      label: 'Battery (BESS)',
      icon: <BatteryCharging className="size-4" strokeWidth={1.8} />,
      accentColor: 'bg-(--node-bess)',
      accentText: 'text-(--info-foreground)',
      accentBorder: 'border-(--node-bess)',
      toggleable: true,
      fields: [
        { key: 'capacity_kw',  label: 'Power',      unit: 'kW',  min: 1,  max: 2000, step: 1 },
        { key: 'storage_kwh',  label: 'Capacity',   unit: 'kWh', min: 1,  max: 10000,step: 1 },
        { key: 'efficiency',   label: 'RTE',         unit: '%',   min: 60, max: 100,  step: 1 },
      ],
    })
  }

  if (topology.hasHeatPump) {
    cards.push({
      id: 'heatPump',
      kind: 'heatPumpNode',
      label: 'Heat pump',
      icon: <Heater className="size-4" strokeWidth={1.8} />,
      accentColor: 'bg-(--node-heat-pump)',
      accentText: 'text-(--danger-foreground)',
      accentBorder: 'border-(--node-heat-pump)',
      toggleable: true,
      fields: [
        { key: 'capacity_kw', label: 'Thermal output', unit: 'kW', min: 1, max: 2000, step: 1 },
        { key: 'efficiency',  label: 'COP',             unit: '',   min: 1.5, max: 7, step: 0.1 },
      ],
    })
  }

  if (topology.hasBoiler) {
    cards.push({
      id: 'boiler',
      kind: 'boilerNode',
      label: 'Boiler',
      icon: <Flame className="size-4" strokeWidth={1.8} />,
      accentColor: 'bg-(--node-boiler)',
      accentText: 'text-(--warning-foreground)',
      accentBorder: 'border-(--node-boiler)',
      toggleable: true,
      fields: [
        { key: 'capacity_kw', label: 'Rated output', unit: 'kW', min: 1, max: 2000, step: 1 },
        { key: 'efficiency',  label: 'Efficiency',   unit: '%',  min: 60, max: 100,  step: 1 },
      ],
    })
  }

  return cards
}

// ── Single asset card ──────────────────────────────────────────────────────────
function AssetCard({
  card,
  state,
  selected,
  onToggle,
  onChange,
  onSelect,
}: {
  card: AssetCardConfig
  state: NodeState
  selected: boolean
  onToggle: () => void
  onChange: (patch: Partial<NodeState>) => void
  onSelect: () => void
}) {
  function handleField(key: keyof NodeState, val: string) {
    const n = parseFloat(val)
    if (!isNaN(n)) onChange({ [key]: n })
  }

  const displayVal = (key: keyof NodeState, v: number) => v

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={onSelect}
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelect() } }}
      className={cn(
        'cursor-pointer rounded-token-xl border-2 bg-(--surface-bg) p-3 transition-[background-color,border-color] duration-150 ease-[cubic-bezier(0.32,0.72,0,1)]',
        'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
        selected ? card.accentBorder : 'border-(--border-subtle) hover:border-(--border-default)',
        !state.enabled && card.toggleable && 'opacity-50',
      )}
    >
      {/* Header */}
      <div className="flex items-center gap-2 mb-2.5">
        <div className={cn('flex h-6 w-6 shrink-0 items-center justify-center rounded-token-md text-(--interactive-primary-text)', card.accentColor)}>
          {card.icon}
        </div>
        <Text size="sm" weight="semibold" className="flex-1 min-w-0 truncate text-(--text-default)">
          {card.label}
        </Text>
        {card.toggleable && (
          <Switch
            checked={state.enabled}
            onCheckedChange={onToggle}
            onClick={(e) => e.stopPropagation()}
            aria-label={`Enable ${card.label}`}
            className="shrink-0"
          />
        )}
        {!card.toggleable && (
          <Badge variant="neutral" size="xs" shape="rounded">
            always on
          </Badge>
        )}
      </div>
      {/* Fields */}
      {card.fields.length > 0 && (
        <div className="flex flex-col gap-2">
          {card.fields.map((f) => (
            <div key={f.key} className="flex items-center gap-2">
              <FieldLabel className="w-24 shrink-0">{f.label}</FieldLabel>
              <div className="flex items-center gap-1 flex-1">
                <Input
                  type="number"
                  aria-label={f.label}
                  value={displayVal(f.key, state[f.key] as number)}
                  min={f.min}
                  max={f.max}
                  step={f.step}
                  disabled={card.toggleable && !state.enabled}
                  onClick={(e) => e.stopPropagation()}
                  onChange={(e) => handleField(f.key, e.target.value)}
                  className={cn(
                    'text-numeric min-w-0 flex-1',
                    card.toggleable && !state.enabled && 'cursor-not-allowed opacity-40',
                  )}
                />
                {f.unit && (
                  <Text as="span" mono size="xs" className={cn('w-7 shrink-0 text-right', card.accentText)}>{f.unit}</Text>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
      {/* Grid special: just show "connected" status */}
      {card.id === 'grid' && (
        <div className="flex items-center gap-1.5 mt-1">
          <div className="w-2 h-2 rounded-full bg-(--success-solid) animate-status-dot motion-reduce:animate-none" />
          <Text size="sm" tone="soft">Grid connected · bidirectional</Text>
        </div>
      )}
    </div>
  );
}

// ── Main export ────────────────────────────────────────────────────────────────
export function AssetCards({
  topology,
  nodeStates,
  selectedNodeId,
  onToggle,
  onChange,
  onSelect,
}: AssetCardsProps) {
  const cards = getCards(topology)

  const DEFAULT_STATE: NodeState = { enabled: true, capacity_kw: 0, efficiency: 1, storage_kwh: 0 }

  return (
    <aside className="w-64 shrink-0 border-l border-(--border-subtle) bg-(--surface-subtle) flex flex-col overflow-y-auto">
      <div className="px-3 pt-3 pb-1">
        <Text size="sm" className="text-eyebrow text-(--text-muted)">
          Assets
        </Text>
      </div>
      <div className="flex flex-col gap-2 p-3 flex-1">
        {cards.map((card) => (
          <AssetCard
            key={card.id}
            card={card}
            state={nodeStates[card.id] ?? DEFAULT_STATE}
            selected={selectedNodeId === card.id}
            onToggle={() => onToggle(card.id)}
            onChange={(patch) => onChange(card.id, patch)}
            onSelect={() => onSelect(card.id)}
          />
        ))}
      </div>
    </aside>
  )
}
