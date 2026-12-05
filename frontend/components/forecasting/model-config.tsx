'use client'

import { useState, type ReactNode } from 'react'
import {
  Alert,
  Button,
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuTrigger,
  Field,
  FieldDescription,
  FieldLabel,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Separator,
  Stack,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
} from '@/components/ui'
import { ChevronDown } from '@/components/ui/solar-icons'
import { cn } from '@/lib/utils'
import type { ForecastModelParam } from '@/lib/api/forecast-tasks'
import type { ForecastWorkbenchModel } from './use-forecast-workbench'

type ModelConfigProps = Pick<
  ForecastWorkbenchModel,
  | 'catalog'
  | 'catalogError'
  | 'selectedModel'
  | 'setSelectedModel'
  | 'modelInfo'
  | 'modelParams'
  | 'setModelParam'
  | 'lookbackDays'
  | 'setLookbackDays'
  | 'autoCandidates'
  | 'setAutoCandidates'
  | 'horizonHours'
  | 'setHorizonHours'
  | 'rollingBacktestWindows'
  | 'setRollingBacktestWindows'
  | 'rollingStride'
  | 'setRollingStride'
>

/** Box of a Select trigger, for a DropdownMenu trigger that must look like one. */
const SELECT_LIKE_TRIGGER = cn(
  'group flex h-7 w-full items-center justify-between gap-2 rounded-md border border-(--border-default) bg-(--surface-bg) px-2.5 text-sm font-normal text-(--text-default) transition-[border-color,box-shadow] active:scale-100',
  'focus-visible:outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/20',
  'disabled:cursor-not-allowed disabled:opacity-50 data-[state=open]:border-ring',
)

/** How the engine issues a forecast of this horizon: from 24 h on, one per test day, ending 25 h after D starts. */
function describeHorizon(hours: number): string {
  if (hours < 24) return 'Rolling forecasts back to back; every step is scored.'
  const lead = Math.max(0, hours - 25)
  if (lead === 0) return 'Issued at the start of day D; day D is scored.'
  const issued = 24 - (lead % 24 || 24)
  const day = lead > 24 ? `D−${Math.ceil(lead / 24)}` : 'D−1'
  return `Issued ${String(issued).padStart(2, '0')}:00 ${day}; the first ${lead} h are shown, not scored. Day D is scored.`
}

function Group({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <Stack as="section" gap={3}>
      <Stack gap={0.5}>
        <Text variant="eyebrow">{title}</Text>
        {description && (
          <Text size="xs" tone="muted">
            {description}
          </Text>
        )}
      </Stack>
      {children}
    </Stack>
  )
}

/** One model parameter from the catalog: numbers get a stepper within the catalog bounds, choices a select. */
function ParamField({ param, value, onChange }: { param: ForecastModelParam; value: number | string | undefined; onChange: (value: number | string) => void }) {
  const id = `param-${param.key}`
  if (param.type === 'select') {
    return (
      <Field>
        <FieldLabel htmlFor={id}>{param.label}</FieldLabel>
        <Select value={String(value ?? param.default)} onValueChange={onChange}>
          <SelectTrigger id={id}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {(param.options ?? []).map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <FieldDescription>{param.description}</FieldDescription>
      </Field>
    )
  }
  return (
    <Input
      id={id}
      label={param.label}
      type="number"
      stepper
      min={param.min ?? undefined}
      max={param.max ?? undefined}
      step={param.step ?? (param.type === 'int' ? 1 : 0.01)}
      value={Number(value ?? param.default)}
      onValueChange={(next) => onChange(param.type === 'int' ? Math.round(next) : next)}
      hint={param.description}
    />
  )
}

/**
 * Model card. Standard = which model (auto tournament or one model) and how it is validated;
 * Advanced = the chosen model's own parameters from the engine catalog.
 * Every run reports all four error metrics; unavailable models are listed but cannot be picked.
 */
export function ModelConfig(props: ModelConfigProps) {
  const { catalog, modelInfo } = props
  const models = catalog?.models ?? []
  const isAuto = props.selectedModel === 'auto'
  // Only a pretrained sequence model (TiDE) takes a user lookback; the others use their own windows.
  const lookback = props.selectedModel === 'tide' ? (modelInfo?.lookback ?? null) : null
  const candidateModels = (catalog?.auto.candidates ?? []).flatMap((id) => catalog?.models.filter((m) => m.id === id) ?? [])
  const params = modelInfo?.params ?? []
  // A pretrained artifact has nothing to tune: no Advanced tab, and no registry blurb under the picker.
  const pretrained = (modelInfo?.required_covariates.length ?? 0) > 0
  const showAdvanced = !pretrained
  const [lookbackDraft, setLookbackDraft] = useState<number | null>(null)

  return (
    <Tabs defaultValue="standard">
      {showAdvanced && (
        <TabsList>
          <TabsTrigger value="standard">Standard</TabsTrigger>
          <TabsTrigger value="advanced">Advanced</TabsTrigger>
        </TabsList>
      )}

      <TabsContent value="standard" className={showAdvanced ? 'pt-4' : undefined}>
        <Stack gap={6}>
          {props.catalogError && (
            <Alert variant="warning" size="compact" role="status" description={`Model catalog unavailable: ${props.catalogError}`} />
          )}

          <Group title="Model" description="Every run reports MAE, RMSE, sMAPE and WQL.">
            <Stack columns={{ base: 1, sm: 2 }} gap={4} align="start">
              <Field>
                <FieldLabel htmlFor="fc-model">Model</FieldLabel>
                <Select value={props.selectedModel} onValueChange={props.setSelectedModel} disabled={models.length === 0}>
                  <SelectTrigger id="fc-model">
                    <SelectValue placeholder="Loading models…" />
                  </SelectTrigger>
                  <SelectContent>
                    {models.map((model) => (
                      <SelectItem
                        key={model.id}
                        value={model.id}
                        disabled={!model.available}
                        title={model.unavailable_reason ?? undefined}
                      >
                        {model.name}
                        {model.available ? '' : ' · unavailable'}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {!pretrained && (
                  <FieldDescription>{modelInfo?.description ?? 'Choose how the forecast is produced.'}</FieldDescription>
                )}
              </Field>
              {isAuto && (
                <Field>
                  <FieldLabel htmlFor="auto-candidates">Candidates</FieldLabel>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      {/* Same box as the Model select next to it (a multi-select has no Select primitive). */}
                      <Button
                        id="auto-candidates"
                        type="button"
                        variant="bare"
                        size="bare"
                        className={SELECT_LIKE_TRIGGER}
                        disabled={candidateModels.length === 0}
                      >
                        <Text as="span" size="sm" truncate className="text-left">
                          {props.autoCandidates.length === candidateModels.length
                            ? `All ${candidateModels.length} models`
                            : props.autoCandidates.map((id) => candidateModels.find((m) => m.id === id)?.name ?? id).join(', ') || 'None'}
                        </Text>
                        <ChevronDown
                          className="size-4 shrink-0 text-(--text-muted) transition-transform duration-150 group-data-[state=open]:rotate-180"
                          aria-hidden="true"
                        />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="start">
                      {candidateModels.map((model) => {
                        const checked = props.autoCandidates.includes(model.id)
                        return (
                          <DropdownMenuCheckboxItem
                            key={model.id}
                            checked={checked}
                            // The last candidate stays: auto needs at least one model to run.
                            disabled={checked && props.autoCandidates.length === 1}
                            onSelect={(event) => event.preventDefault()}
                            onCheckedChange={(on) =>
                              props.setAutoCandidates(
                                candidateModels
                                  .map((m) => m.id)
                                  .filter((id) => (id === model.id ? on === true : props.autoCandidates.includes(id))),
                              )
                            }
                          >
                            {model.name}
                          </DropdownMenuCheckboxItem>
                        )
                      })}
                    </DropdownMenuContent>
                  </DropdownMenu>
                  <FieldDescription>Each one runs on the test range; the lowest RMSE wins.</FieldDescription>
                </Field>
              )}
            </Stack>
          </Group>

          <Separator />

          <Group
            title="Testing configuration"
            description="How far each forecast reaches and how it is back-tested. The test range is set on the data profile."
          >
            <Stack columns={{ base: 1, sm: 2 }} gap={4} align="start">
              <Input
                id="horizon-hours"
                label="Forecast horizon"
                type="number"
                stepper
                unit="h"
                min={1}
                max={168}
                value={props.horizonHours}
                onValueChange={(next) => props.setHorizonHours(Math.max(0, Math.round(next)))}
                hint={describeHorizon(props.horizonHours)}
              />
              {lookback && (
                <Input
                  id="lookback-hours"
                  label="Lookback"
                  type="number"
                  stepper
                  unit="h"
                  min={lookback.min_days * 24}
                  step={24}
                  disabled={!lookback.editable}
                  // The draft keeps partial input (e.g. "3" on the way to "336"); it commits on blur, raised to the minimum.
                  value={lookbackDraft ?? (props.lookbackDays ?? lookback.default_days ?? lookback.min_days) * 24}
                  onValueChange={(next) => setLookbackDraft(next)}
                  onBlur={() => {
                    if (lookbackDraft != null) props.setLookbackDays(Math.max(lookback.min_days, Math.round(lookbackDraft / 24)))
                    setLookbackDraft(null)
                  }}
                />
              )}
              <Input
                id="backtest-windows"
                label="Backtest windows"
                type="number"
                stepper
                min={0}
                max={10}
                value={props.rollingBacktestWindows}
                onValueChange={(next) => props.setRollingBacktestWindows(Math.round(next))}
                hint="Past forecast origins replayed."
              />
              <Input
                id="rolling-stride"
                label="Backtest stride"
                type="number"
                stepper
                unit="h"
                min={1}
                max={168}
                value={props.rollingStride}
                onValueChange={(next) => props.setRollingStride(Math.round(next))}
                hint="Gap between backtest origins."
              />
            </Stack>
          </Group>
        </Stack>
      </TabsContent>

      {showAdvanced && (
      <TabsContent value="advanced" className="pt-4">
        {isAuto ? (
          <Text size="sm" tone="muted">
            Auto runs every candidate with its own defaults. Pick one model under Standard to tune its parameters.
          </Text>
        ) : (
          <Group title={`${modelInfo?.name ?? 'Model'} configuration`}>
            <Stack columns={{ base: 1, sm: 2 }} gap={4} align="start">
              {params.map((param) => (
                <ParamField
                  key={param.key}
                  param={param}
                  value={props.modelParams[param.key]}
                  onChange={(value) => props.setModelParam(param.key, value)}
                />
              ))}
              {params.length === 0 && (
                <Text size="sm" tone="muted">
                  This model has no tunable parameters.
                </Text>
              )}
            </Stack>
          </Group>
        )}
      </TabsContent>
      )}
    </Tabs>
  )
}
