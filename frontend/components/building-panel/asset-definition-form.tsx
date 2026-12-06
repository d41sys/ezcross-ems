'use client'

import { useId, useMemo, useState, type FormEvent } from 'react'
import {
  Alert,
  Badge,
  Button,
  FieldLabel,
  InputGroup,
  InputGroupAddon,
  InputGroupInput,
  InputGroupText,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Separator,
  Switch,
  Text,
} from '@/components/ui'
import {
  formatFieldLimit,
  getAssetDefinition,
  getDefaultAssetValues,
  validateAssetConfig,
  type AssetCarrier,
  type AssetFieldDefinition,
  type AssetFieldValue,
  type AssetTypeDefinition,
  type AssetValidationResult,
} from '@/lib/asset-definitions'
import { cn } from '@/lib/utils'

const SHORT_UNIT: Record<string, string> = {
  'kW/time-step': 'kW/step',
}

const CARRIER_LABEL: Record<AssetCarrier, string> = {
  electricity: 'Electricity',
  heat: 'Heat',
  cooling: 'Cooling',
  mobility: 'Mobility',
  gas: 'Gas / P2X',
  'multi-energy': 'Multi-energy',
}

export interface AssetDefinitionFormProps {
  /** Explicit asset type definition; takes precedence over `assetType`. */
  definition?: AssetTypeDefinition
  /** Asset type key resolved from the registry when `definition` is omitted. */
  assetType?: string
  /** Initial values merged over definition defaults (uncontrolled mode). */
  initialValues?: Readonly<Record<string, unknown>>
  /** Controlled raw values map (e.g. when embedded in a parent inspector with its own Save button). */
  values?: Readonly<Record<string, unknown>>
  /** Called whenever any field changes, with the updated raw values and live validation result. */
  onValuesChange?: (rawValues: Record<string, unknown>, validation: AssetValidationResult) => void
  /** Called on submit ONLY when every field and cross-field rule passes validation. */
  onSubmit?: (values: Record<string, AssetFieldValue>) => void
  /** Label for the standalone submit button when `onSubmit` is provided. */
  submitLabel?: string
  /** Show the asset header (label, carrier badge, description). Default: true. */
  showHeader?: boolean
  /** Group fields by `field.section` when sections are defined. Default: true. */
  showSections?: boolean
  /** Force all validation errors to display (e.g. after a parent submit attempt). */
  showAllErrors?: boolean
  /** Disable all form inputs and actions. */
  disabled?: boolean
  /** Compact layout tuned for narrow inspector accordions. */
  compact?: boolean
  className?: string
}

interface FieldGroupBucket {
  section: string | null
  fields: AssetFieldDefinition[]
}

function groupFieldsBySection(fields: readonly AssetFieldDefinition[], showSections: boolean): FieldGroupBucket[] {
  if (!showSections || !fields.some((field) => field.section)) {
    return [{ section: null, fields: [...fields] }]
  }

  const buckets: FieldGroupBucket[] = []
  const byName = new Map<string, FieldGroupBucket>()

  for (const field of fields) {
    const sectionName = field.section ?? 'Parameters'
    let bucket = byName.get(sectionName)
    if (!bucket) {
      bucket = { section: sectionName, fields: [] }
      byName.set(sectionName, bucket)
      buckets.push(bucket)
    }
    bucket.fields.push(field)
  }

  return buckets
}

function toDisplayInputValue(raw: unknown): string {
  if (raw === undefined || raw === null) return ''
  return String(raw)
}

function toDisplayBooleanValue(raw: unknown, fallback: AssetFieldValue): boolean {
  if (typeof raw === 'boolean') return raw
  if (raw === 'true') return true
  if (raw === 'false') return false
  return Boolean(fallback)
}

/**
 * Schema-driven inspector form rendered purely from an `AssetTypeDefinition`.
 * Supports numeric fields (with inline units and visible min/max limits),
 * select fields, boolean toggles, and cross-field physics validation.
 */
export function AssetDefinitionForm({
  definition,
  assetType,
  initialValues,
  values: controlledValues,
  onValuesChange,
  onSubmit,
  submitLabel = 'Save configuration',
  showHeader = true,
  showSections = true,
  showAllErrors = false,
  disabled = false,
  compact = false,
  className,
}: AssetDefinitionFormProps) {
  const formId = useId()
  const resolvedDefinition = definition ?? (assetType ? getAssetDefinition(assetType) : undefined)

  const definitionKey = resolvedDefinition?.type ?? assetType ?? ''
  const [prevKey, setPrevKey] = useState(definitionKey)
  const [uncontrolledValues, setUncontrolledValues] = useState<Record<string, unknown>>(() =>
    resolvedDefinition ? getDefaultAssetValues(resolvedDefinition, initialValues) : {},
  )
  const [touchedFields, setTouchedFields] = useState<ReadonlySet<string>>(() => new Set())
  const [submitted, setSubmitted] = useState(false)

  if (prevKey !== definitionKey) {
    setPrevKey(definitionKey)
    setUncontrolledValues(resolvedDefinition ? getDefaultAssetValues(resolvedDefinition, initialValues) : {})
    setTouchedFields(new Set())
    setSubmitted(false)
  }

  const currentValues = useMemo<Record<string, unknown>>(() => {
    if (!resolvedDefinition) return {}
    if (controlledValues) {
      const defaults = getDefaultAssetValues(resolvedDefinition)
      const merged: Record<string, unknown> = { ...defaults }
      for (const field of resolvedDefinition.fields) {
        if (Object.prototype.hasOwnProperty.call(controlledValues, field.key) && controlledValues[field.key] !== undefined) {
          merged[field.key] = controlledValues[field.key]
        }
      }
      return merged
    }
    return uncontrolledValues
  }, [controlledValues, resolvedDefinition, uncontrolledValues])

  const validation = useMemo<AssetValidationResult>(() => {
    if (!resolvedDefinition) {
      return { valid: false, values: {}, fieldErrors: {}, formErrors: [], invalidFields: new Set() }
    }
    return validateAssetConfig(resolvedDefinition, currentValues)
  }, [currentValues, resolvedDefinition])

  if (!resolvedDefinition) {
    return (
      <Alert
        variant="warning"
        size="compact"
        title="Unknown asset type"
        description={
          assetType
            ? `No asset definition is registered for "${assetType}".`
            : 'Provide an asset definition or a registered asset type.'
        }
        className={className}
      />
    )
  }

  const activeDefinition = resolvedDefinition
  const revealAll = submitted || showAllErrors

  const visibleFieldErrors: Record<string, string> = {}
  for (const [key, message] of Object.entries(validation.fieldErrors)) {
    if (revealAll || touchedFields.has(key)) {
      visibleFieldErrors[key] = message
    }
  }

  const visibleFormErrors: string[] = []
  const crossFieldInvalidKeys = new Set<string>()
  for (const rule of activeDefinition.crossFieldRules ?? []) {
    const implicated = rule.fields ?? []
    const anyTouched = revealAll || implicated.length === 0 || implicated.some((key) => touchedFields.has(key))
    if (!anyTouched) continue
    const missingOrErrored = implicated.some(
      (key) => validation.fieldErrors[key] !== undefined || validation.values[key] === undefined,
    )
    if (implicated.length > 0 && missingOrErrored) continue
    const err = rule.validate(validation.values, activeDefinition)
    if (err) {
      visibleFormErrors.push(err)
      for (const key of implicated) {
        crossFieldInvalidKeys.add(key)
      }
    }
  }

  const visibleFieldErrorCount = Object.keys(visibleFieldErrors).length
  const hasVisibleErrors = visibleFieldErrorCount > 0 || visibleFormErrors.length > 0
  const buckets = groupFieldsBySection(activeDefinition.fields, showSections)

  function handleFieldChange(fieldKey: string, nextValue: unknown) {
    const nextValues: Record<string, unknown> = {
      ...currentValues,
      [fieldKey]: nextValue,
    }
    if (!controlledValues) {
      setUncontrolledValues(nextValues)
    }
    setTouchedFields((prev) => {
      if (prev.has(fieldKey)) return prev
      const next = new Set(prev)
      next.add(fieldKey)
      return next
    })
    const nextValidation = validateAssetConfig(activeDefinition, nextValues)
    onValuesChange?.(nextValues, nextValidation)
  }

  function handleFormSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setSubmitted(true)
    const result = validateAssetConfig(activeDefinition, currentValues)
    if (!result.valid) {
      return
    }
    onSubmit?.(result.values)
  }

  function renderField(field: AssetFieldDefinition) {
    const fieldId = `${formId}-${field.key}`
    const limitText = formatFieldLimit(field)
    const limitId = limitText ? `${fieldId}-limit` : undefined
    const hintId = field.hint ? `${fieldId}-hint` : undefined
    const errorMessage = visibleFieldErrors[field.key]
    const errorId = errorMessage ? `${fieldId}-error` : undefined
    const isInvalid = Boolean(errorMessage) || crossFieldInvalidKeys.has(field.key)
    const describedBy = [limitId, hintId, errorId].filter(Boolean).join(' ') || undefined

    if (field.kind === 'boolean') {
      const checked = toDisplayBooleanValue(currentValues[field.key], field.defaultValue)
      return (
        <div
          key={field.key}
          data-testid={`asset-field-${field.key}`}
          className="flex flex-col gap-1 py-0.5"
        >
          <div className="flex min-h-8 items-center justify-between gap-3">
            <div className="flex min-w-0 flex-col gap-0.5">
              <FieldLabel
                htmlFor={fieldId}
                className="text-[13px] font-medium text-(--text-soft)"
              >
                {field.label}
              </FieldLabel>
              {field.hint ? (
                <Text id={hintId} variant="caption" tone="muted" className="leading-snug text-pretty">
                  {field.hint}
                </Text>
              ) : null}
            </div>
            <Switch
              id={fieldId}
              checked={checked}
              disabled={disabled}
              ariaLabel={field.label}
              aria-invalid={isInvalid || undefined}
              aria-describedby={describedBy}
              onCheckedChange={(nextChecked) => handleFieldChange(field.key, nextChecked)}
            />
          </div>
          {errorMessage ? (
            <Text id={errorId} role="alert" variant="caption" tone="danger" className="leading-snug">
              {errorMessage}
            </Text>
          ) : null}
        </div>
      )
    }

    if (field.kind === 'select') {
      const selected = toDisplayInputValue(currentValues[field.key])
      return (
        <div
          key={field.key}
          data-testid={`asset-field-${field.key}`}
          className="flex flex-col gap-1 py-0.5"
        >
          <div className="flex min-h-8 items-center justify-between gap-3">
            <div className="flex min-w-0 flex-col gap-0.5">
              <FieldLabel
                htmlFor={fieldId}
                className="text-[13px] font-medium text-(--text-soft)"
              >
                {field.label}
              </FieldLabel>
              {field.hint ? (
                <Text id={hintId} variant="caption" tone="muted" className="leading-snug text-pretty">
                  {field.hint}
                </Text>
              ) : null}
            </div>
            <div className="w-36 shrink-0">
              <Select
                value={selected}
                disabled={disabled}
                onValueChange={(nextValue) => handleFieldChange(field.key, nextValue)}
              >
                <SelectTrigger
                  id={fieldId}
                  aria-label={field.label}
                  aria-invalid={isInvalid || undefined}
                  aria-describedby={describedBy}
                  className={cn(
                    'h-7 rounded-[8px] text-[13px]',
                    isInvalid && 'border-(--danger-border)',
                  )}
                >
                  <SelectValue placeholder={`Select ${field.label.toLowerCase()}`} />
                </SelectTrigger>
                <SelectContent>
                  {(field.options ?? []).map((option) => (
                    <SelectItem key={option.value} value={option.value}>
                      {option.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>
          {errorMessage ? (
            <Text id={errorId} role="alert" variant="caption" tone="danger" className="leading-snug">
              {errorMessage}
            </Text>
          ) : null}
        </div>
      )
    }

    // Numeric field
    const suffix = field.unit ? (SHORT_UNIT[field.unit] ?? field.unit) : ''
    const displayValue = toDisplayInputValue(currentValues[field.key])

    return (
      <div
        key={field.key}
        data-testid={`asset-field-${field.key}`}
        className="flex flex-col gap-1 py-0.5"
      >
        <div className="flex min-h-8 items-center justify-between gap-3">
          <div className="flex min-w-0 flex-col gap-0.5">
            <FieldLabel
              htmlFor={fieldId}
              className={cn(
                'truncate font-normal text-(--text-soft)',
                compact ? 'text-xs' : 'text-[13px] font-medium',
              )}
            >
              {field.label}
            </FieldLabel>
            {limitText ? (
              <Text
                id={limitId}
                variant="caption"
                tone="muted"
                className="tabular-nums leading-snug"
              >
                Limits: {limitText}
              </Text>
            ) : null}
            {field.hint ? (
              <Text id={hintId} variant="caption" tone="muted" className="leading-snug text-pretty">
                {field.hint}
              </Text>
            ) : null}
          </div>
          <InputGroup
            className={cn(
              'h-7 shrink-0 rounded-[8px]',
              compact ? 'w-28' : 'w-32',
              isInvalid && 'border-(--danger-border)',
            )}
          >
            <InputGroupInput
              id={fieldId}
              type="number"
              inputMode="decimal"
              min={field.min}
              max={field.max}
              step={field.step}
              disabled={disabled}
              value={displayValue}
              aria-invalid={isInvalid || undefined}
              aria-describedby={describedBy}
              onChange={(event) => handleFieldChange(field.key, event.target.value)}
              className="min-w-0 px-2 text-right text-[13px] tabular-nums [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
            />
            {suffix ? (
              <InputGroupAddon align="inline-end" className="pr-2 pl-0">
                <InputGroupText className="text-[11px] tabular-nums">{suffix}</InputGroupText>
              </InputGroupAddon>
            ) : null}
          </InputGroup>
        </div>
        {errorMessage ? (
          <Text id={errorId} role="alert" variant="caption" tone="danger" className="leading-snug">
            {errorMessage}
          </Text>
        ) : null}
      </div>
    )
  }

  const content = (
    <div
      data-testid="asset-definition-form"
      data-asset-type={activeDefinition.type}
      className={cn('flex flex-col gap-3', className)}
    >
      {showHeader ? (
        <div className="flex flex-col gap-1 border-b border-(--border-subtle) pb-2.5">
          <div className="flex items-center justify-between gap-2">
            <Text as="h3" size="base" weight="semibold" className="text-[16px] leading-snug">
              {activeDefinition.label}
            </Text>
            <div className="flex shrink-0 items-center gap-1.5">
              <Badge variant="neutral" size="xs">
                {activeDefinition.shortLabel}
              </Badge>
              <Badge variant="info" size="xs">
                {CARRIER_LABEL[activeDefinition.carrier]}
              </Badge>
            </div>
          </div>
          <Text variant="caption" tone="muted" className="leading-relaxed text-pretty">
            {activeDefinition.description}
          </Text>
        </div>
      ) : null}

      {activeDefinition.fields.length === 0 ? (
        <Text size="sm" tone="muted">
          No configurable parameters: this asset runs on fixed system defaults.
        </Text>
      ) : (
        <div className="flex flex-col gap-3">
          {buckets.map((bucket) => (
            <div key={bucket.section ?? 'default'} className="flex flex-col gap-1.5">
              {bucket.section ? (
                <div className="flex items-center gap-2.5 pt-0.5">
                  <Text variant="eyebrow" as="h4" className="shrink-0 text-[11px]">
                    {bucket.section}
                  </Text>
                  <Separator className="min-w-0 flex-1" />
                </div>
              ) : null}
              <div className="flex flex-col gap-1">{bucket.fields.map(renderField)}</div>
            </div>
          ))}
        </div>
      )}

      {visibleFormErrors.length > 0 ? (
        <Alert
          variant="danger"
          size="compact"
          title="Invalid asset configuration"
          description={
            <div className="flex flex-col gap-0.5">
              {visibleFormErrors.map((message) => (
                <Text key={message} variant="caption" tone="danger" className="leading-snug">
                  {message}
                </Text>
              ))}
            </div>
          }
        />
      ) : visibleFieldErrorCount > 0 && onSubmit ? (
        <Alert
          variant="danger"
          size="compact"
          description={
            visibleFieldErrorCount === 1
              ? 'Fix the highlighted parameter before saving.'
              : `Fix ${visibleFieldErrorCount} highlighted parameters before saving.`
          }
        />
      ) : null}

      {onSubmit ? (
        <div className="flex items-center justify-end gap-2 border-t border-(--border-subtle) pt-2.5">
          <Button
            type="submit"
            size="sm"
            disabled={disabled || hasVisibleErrors}
            className="h-7 rounded-[8px] px-3 text-[13px]"
          >
            {submitLabel}
          </Button>
        </div>
      ) : null}
    </div>
  )

  if (onSubmit) {
    return (
      <form
        noValidate
        onSubmit={handleFormSubmit}
        aria-label={`${activeDefinition.label} configuration`}
      >
        {content}
      </form>
    )
  }

  return content
}
