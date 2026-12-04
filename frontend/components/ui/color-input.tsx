'use client'

import * as React from 'react'
import { Pipette } from 'lucide-react'
import * as PopoverPrimitive from '@radix-ui/react-popover'

import { cn } from '@/lib/utils'
import { Button } from './button'
import { Input } from './input'
import { Text } from './text'
import {
  OVERLAY_PANEL,
  OVERLAY_ANIMATION,
} from './internal/overlay-classes'

/* ── Energy Node & Brand Palette ─────────────────────────────────────────── */

export const ENERGY_COLOR_SWATCHES = [
  { hex: '#f59e0b', label: 'Solar PV' },
  { hex: '#3b82f6', label: 'Battery BESS' },
  { hex: '#8b5cf6', label: 'EV Charging Fleet' },
  { hex: '#ef4444', label: 'Heat Pump / Thermal' },
  { hex: '#f97316', label: 'CHP / Boiler' },
  { hex: '#6b7280', label: 'Grid Feeder' },
  { hex: '#22c55e', label: 'Electric Demand' },
  { hex: '#06b6d4', label: 'Wind Generation' },
  { hex: '#14b8a6', label: 'Hydrogen Electrolyzer' },
  { hex: '#0B6E3B', label: 'DigiRES Brand Primary' },
]

const DEFAULT_SWATCHES = ENERGY_COLOR_SWATCHES.map((s) => s.hex)

/* ── ColorSwatch ─────────────────────────────────────────────────────────── */

export interface ColorSwatchProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  color: string
  isSelected?: boolean
  size?: 'sm' | 'default' | 'lg'
}

const swatchSizes = {
  sm: 'size-6',
  default: 'size-8',
  lg: 'size-10',
}

export const ColorSwatch = React.forwardRef<HTMLButtonElement, ColorSwatchProps>(
  (
    {
      color,
      isSelected = false,
      size = 'default',
      className,
      style,
      ...props
    },
    ref
  ) => {
    return (
      <Button
        ref={ref}
        type="button"
        variant="bare"
        size="bare"
        role="option"
        aria-selected={isSelected}
        aria-label={props['aria-label'] ?? color}
        style={{ backgroundColor: color, ...style }}
        className={cn(
          'relative rounded-md border border-[color:color-mix(in_srgb,var(--text-default)_16%,transparent)] transition-transform duration-150 hover:scale-105 active:scale-95',
          'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
          isSelected && 'ring-2 ring-ring ring-offset-2 ring-offset-background',
          swatchSizes[size],
          className
        )}
        {...props}
      />
    )
  }
)
ColorSwatch.displayName = 'ColorSwatch'

/* ── ColorInput ──────────────────────────────────────────────────────────── */

export interface ColorInputProps {
  value: string
  onChange: (e: React.ChangeEvent<HTMLInputElement>) => void
  swatches?: string[]
  className?: string
  /** Whether to render as a popover dropdown trigger instead of an inline panel */
  popover?: boolean
  label?: string
  disabled?: boolean
}

function isValidHex(hex: string): boolean {
  return /^#[0-9a-fA-F]{6}$/.test(hex)
}

function makeSyntheticEvent(value: string): React.ChangeEvent<HTMLInputElement> {
  return { target: { value } } as React.ChangeEvent<HTMLInputElement>
}

export function ColorInput({
  value,
  onChange,
  swatches = DEFAULT_SWATCHES,
  className,
  popover = false,
  label = 'Select color',
  disabled = false,
}: ColorInputProps) {
  const [hexInput, setHexInput] = React.useState(value)
  const [prevValue, setPrevValue] = React.useState(value)
  if (prevValue !== value) {
    setPrevValue(value)
    setHexInput(value)
  }
  const [recentColors, setRecentColors] = React.useState<string[]>([])

  /** Apply a colour live (typing, dragging the native picker, clicking a swatch). */
  const applyColor = (hex: string) => {
    setHexInput(hex)
    onChange(makeSyntheticEvent(hex))
  }

  /**
   * Remember a custom colour once the user commits it (native picker closed,
   * hex field blurred / Enter). Live input events must not flood the list, and
   * presets are already one click away.
   */
  const rememberColor = (hex: string) => {
    if (!isValidHex(hex) || swatches.some((s) => s.toLowerCase() === hex.toLowerCase())) return
    setRecentColors((prev) => [hex, ...prev.filter((c) => c.toLowerCase() !== hex.toLowerCase())].slice(0, 5))
  }

  const handleHexChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const raw = e.target.value
    setHexInput(raw)
    const normalized = raw.startsWith('#') ? raw : `#${raw}`
    if (isValidHex(normalized)) onChange(makeSyntheticEvent(normalized))
  }

  const commitHex = () => {
    const normalized = hexInput.startsWith('#') ? hexInput : `#${hexInput}`
    rememberColor(normalized)
  }

  const panelContent = (
    <div
      data-slot="color-panel"
      className={cn('flex flex-col gap-3 p-3 max-w-xs', className)}
    >
      {/* Preset Swatches Grid */}
      <div className="space-y-1.5">
        <Text variant="eyebrow" className="block">
          Asset & Energy Presets
        </Text>
        <div
          role="listbox"
          aria-label="Preset colors"
          className="grid grid-cols-5 gap-1.5"
        >
          {swatches.map((hex) => {
            const isSelected = hex.toLowerCase() === value.toLowerCase()
            return (
              <ColorSwatch
                key={hex}
                color={hex}
                isSelected={isSelected}
                onClick={() => applyColor(hex)}
                size="sm"
                aria-label={hex}
              />
            )
          })}
        </div>
      </div>

      {/* Recent Colors */}
      {recentColors.length > 0 && (
        <div className="space-y-1.5">
          <Text variant="eyebrow" className="block">
            Recent Colors
          </Text>
          <div className="flex items-center gap-1.5">
            {recentColors.map((hex) => (
              <ColorSwatch
                key={hex}
                color={hex}
                isSelected={hex.toLowerCase() === value.toLowerCase()}
                onClick={() => applyColor(hex)}
                size="sm"
                aria-label={hex}
              />
            ))}
          </div>
        </div>
      )}

      {/* Hex Field & Native Color Eyedropper */}
      <div className="flex items-center gap-2 pt-1 border-t border-(--border-subtle)">
        <div className="relative flex-1">
          <Input
            value={hexInput}
            onChange={handleHexChange}
            onBlur={commitHex}
            onKeyDown={(e) => {
              if (e.key === 'Enter') commitHex()
            }}
            placeholder="#22c55e"
            aria-label="Hex colour code"
            inputSize="sm"
            className="text-numeric font-mono text-xs pl-7"
          />
          <div
            className="absolute left-2.5 top-1/2 -translate-y-1/2 size-3 rounded-full border border-(--border-subtle)"
            style={{ backgroundColor: isValidHex(hexInput) ? hexInput : value }}
          />
        </div>

        {/* Native color picker trigger */}
        <label
          className="relative inline-flex size-9 cursor-pointer items-center justify-center rounded-md border border-(--border-default) bg-(--surface-bg) text-(--text-muted) hover:text-(--text-default) hover:bg-(--surface-subtle) transition-colors"
          title="Pick custom colour"
        >
          <Pipette className="size-4" />
          <input
            type="color"
            value={isValidHex(hexInput) ? hexInput : value}
            onChange={(e) => applyColor(e.target.value)}
            onBlur={(e) => rememberColor(e.target.value)}
            className="sr-only"
            aria-label="Native color picker"
          />
        </label>
      </div>
    </div>
  )

  if (popover) {
    return (
      <PopoverPrimitive.Root>
        <PopoverPrimitive.Trigger asChild>
          <Button
            type="button"
            variant="bare"
            size="bare"
            disabled={disabled}
            aria-label={label}
            data-slot="color-input-trigger"
            className={cn(
              'flex h-10 items-center gap-2.5 rounded-md border border-(--border-default) bg-(--surface-bg) px-3 py-2 text-sm font-normal text-(--text-default) transition-[border-color,box-shadow] active:scale-100',
              'focus-visible:outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/20',
              'disabled:cursor-not-allowed disabled:opacity-50'
            )}
          >
            <div
              className="size-4 rounded-full border border-[color:color-mix(in_srgb,var(--text-default)_20%,transparent)]"
              style={{ backgroundColor: value }}
            />
            <Text as="span" mono size="xs" className="font-mono">{value}</Text>
          </Button>
        </PopoverPrimitive.Trigger>
        <PopoverPrimitive.Portal>
          <PopoverPrimitive.Content
            data-slot="color-input-content"
            align="start"
            sideOffset={4}
            className={cn('z-50', OVERLAY_PANEL, OVERLAY_ANIMATION)}
          >
            {panelContent}
          </PopoverPrimitive.Content>
        </PopoverPrimitive.Portal>
      </PopoverPrimitive.Root>
    )
  }

  return (
    <div className="rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-1">
      {panelContent}
    </div>
  )
}
