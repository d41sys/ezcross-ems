'use client'

import { useId, useMemo } from 'react'
import { AlignLeft, ChevronDown, CircleAlert, CircleCheck, FileJson } from '@/components/ui/solar-icons'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
  Field,
  FieldDescription,
  FieldLabel,
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupTextarea,
  Text,
} from '@/components/ui'
import { cn } from '@/lib/utils'

export interface TemplatePreset {
  id: string
  label: string
  description: string
  config: Record<string, unknown>
}

/** Starting payloads per service; the keys mirror what the beat worker reads (`schedule_task.py`). */
export const TEMPLATE_PRESETS: TemplatePreset[] = [
  {
    id: 'forecasting',
    label: 'Forecasting',
    description: 'Dataset target, covariates and horizon',
    config: {
      service: 'forecasting',
      engine_id: 'innova',
      dataset_id: null,
      target_column: null,
      covariate_columns: [],
      algorithm_ids: [],
      kpi_ids: [],
      time_series_inputs: [],
      target_role: 'load',
      forecast_horizon_days: 60,
      model_selection: {},
    },
  },
  {
    id: 'optimisation',
    label: 'Optimisation',
    description: 'Environment dispatch with cost KPIs',
    config: {
      service: 'optimisation',
      engine_id: 'ezcross',
      environment_id: null,
      algorithm_ids: ['cplex'],
      kpi_ids: ['total_cost_eur', 'peak_reduction_pct', 'self_sufficiency_pct'],
    },
  },
]

export function stringifyTemplate(config: Record<string, unknown>): string {
  return JSON.stringify(config, null, 2)
}

export type TemplateCheck =
  | { ok: true; value: Record<string, unknown> }
  | { ok: false; message: string }

/** Parses the editor text; errors carry a line/column when the engine reports a position. */
export function checkTemplate(text: string): TemplateCheck {
  if (!text.trim()) return { ok: false, message: 'Template is empty.' }
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch (err) {
    const raw = err instanceof Error ? err.message : String(err)
    const position = /position (\d+)/.exec(raw)
    const reason = raw
      .replace(/^JSON Parse error:\s*/i, '')
      .replace(/,?\s*"[^"]*"\s*is not valid JSON$/i, '')
      .replace(/\s*in JSON at position \d+.*$/i, '')
      .trim()
    if (position) {
      const before = text.slice(0, Number(position[1])).split('\n')
      return {
        ok: false,
        message: `Line ${before.length}, column ${before[before.length - 1].length + 1}: ${reason}`,
      }
    }
    return { ok: false, message: reason || 'Invalid JSON.' }
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return { ok: false, message: 'Template must be a JSON object.' }
  }
  return { ok: true, value: parsed as Record<string, unknown> }
}

export interface TemplateJsonEditorProps {
  value: string
  onChange: (value: string) => void
  id?: string
  label?: string
  hint?: string
  className?: string
}

/**
 * Code surface for a schedule's template payload: line-number gutter, monospace, live JSON
 * validation, per-service presets and one-click formatting. Built on `InputGroup`.
 */
export function TemplateJsonEditor({
  value,
  onChange,
  id,
  label = 'Template JSON',
  hint,
  className,
}: TemplateJsonEditorProps) {
  const generatedId = useId()
  const editorId = id ?? generatedId
  const statusId = `${editorId}-status`
  const hintId = hint ? `${editorId}-hint` : undefined

  const check = useMemo(() => checkTemplate(value), [value])
  const lines = useMemo(() => value.split('\n'), [value])
  const longestLine = useMemo(() => lines.reduce((max, line) => Math.max(max, line.length), 0), [lines])
  const service = check.ok && typeof check.value.service === 'string' ? check.value.service : null
  const keyCount = check.ok ? Object.keys(check.value).length : 0

  return (
    <Field data-invalid={!check.ok || undefined} className={className}>
      <FieldLabel htmlFor={editorId}>{label}</FieldLabel>
      <InputGroup className="overflow-hidden">
        <InputGroupAddon
          align="block-start"
          className="cursor-default justify-between gap-2 border-b border-(--border-subtle) bg-(--surface-subtle) py-1.5 pl-3 pr-1.5"
        >
          <Text as="span" mono size="xs" tone="muted" className="inline-flex items-center gap-1.5">
            <FileJson className="size-3.5" aria-hidden="true" />
            JSON
          </Text>
          <div className="flex items-center gap-1">
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <InputGroupButton size="sm">
                  Insert template
                  <ChevronDown aria-hidden="true" />
                </InputGroupButton>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuLabel>Presets per service</DropdownMenuLabel>
                {TEMPLATE_PRESETS.map((preset) => (
                  <DropdownMenuItem
                    key={preset.id}
                    onSelect={() => onChange(stringifyTemplate(preset.config))}
                    className="flex-col items-start gap-0.5 py-2"
                  >
                    <Text as="span" variant="inherit" weight="medium">
                      {preset.label}
                    </Text>
                    <Text as="span" variant="caption">
                      {preset.description}
                    </Text>
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
            <InputGroupButton
              size="sm"
              disabled={!check.ok}
              onClick={() => check.ok && onChange(stringifyTemplate(check.value))}
            >
              <AlignLeft aria-hidden="true" />
              Format
            </InputGroupButton>
          </div>
        </InputGroupAddon>

        {/* Gutter + editor scroll together; the textarea grows to its content. */}
        <div className="flex max-h-72 min-h-40 w-full overflow-auto">
          <Text
            as="div"
            mono
            aria-hidden="true"
            className="sticky left-0 z-10 shrink-0 select-none whitespace-pre border-r border-(--border-subtle) bg-(--surface-subtle) py-2 pl-3 pr-2.5 text-right text-xs leading-5 text-(--text-muted)"
          >
            {lines.map((_, i) => i + 1).join('\n')}
          </Text>
          <InputGroupTextarea
            id={editorId}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            rows={lines.length}
            wrap="off"
            spellCheck={false}
            autoCapitalize="off"
            autoCorrect="off"
            aria-invalid={!check.ok || undefined}
            aria-describedby={[statusId, hintId].filter(Boolean).join(' ')}
            style={{ minWidth: `${longestLine + 4}ch` }}
            className="overflow-hidden whitespace-pre px-3 py-2 font-mono text-xs leading-5"
          />
        </div>

        <InputGroupAddon
          align="block-end"
          id={statusId}
          aria-live="polite"
          className={cn(
            'cursor-default gap-1.5 border-t border-(--border-subtle) py-1.5 font-normal',
            check.ok ? 'text-(--text-muted)' : 'text-(--danger-foreground)',
          )}
        >
          {check.ok ? (
            <>
              <CircleCheck className="size-3.5 text-(--success-foreground)" aria-hidden="true" />
              <Text as="span" size="xs" tone="soft">
                Valid JSON
              </Text>
              <Text as="span" mono size="xs" tone="muted" truncate>
                {keyCount} {keyCount === 1 ? 'key' : 'keys'}
                {service ? ` · service: ${service}` : ''}
              </Text>
            </>
          ) : (
            <>
              <CircleAlert className="size-3.5 shrink-0" aria-hidden="true" />
              <Text as="span" size="xs" tone="danger" className="min-w-0 break-words">
                {check.message}
              </Text>
            </>
          )}
        </InputGroupAddon>
      </InputGroup>
      {hint && <FieldDescription id={hintId}>{hint}</FieldDescription>}
    </Field>
  )
}
