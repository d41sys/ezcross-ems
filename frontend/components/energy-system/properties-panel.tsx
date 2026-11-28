'use client'

import { useEffect, useRef, useState, type ChangeEvent } from 'react'
import type { ReactNode } from 'react'
import { BatteryCharging, Building2, Cable, CarFront, Check, ChevronDown, ChevronUp, Flame, GitBranch, Network, Pencil, Power, SolarPanel, Square, Type, X, Zap } from 'lucide-react'
import { Badge, Button, Collapse, Field, FieldDescription, FieldLabel, FileUpload, Input, Text, Textarea } from '@/components/ui'
import { cn } from '@/lib/utils'
import {
  COLLAPSED_PANEL_VISIBLE_ROWS,
  PANEL_BOTTOM_FADE_CLASS,
  PANEL_MORE_BUTTON_CLASS,
} from '@/lib/panel-disclosure'
import { getEditorSidePanelClass } from '@/lib/environment-editor-layout'
import type { EnergyNodeKind, NodeState } from './types'
import { ASSET_FIELDS, type FieldDef, type NumericNodeStateKey } from '@/components/asset-forms/field-schemas'

interface PropertiesPanelProps {
  nodeId: string
  nodeKind: EnergyNodeKind
  nodeLabel: string
  state: NodeState
  onClose: () => void
  onChange: (id: string, patch: Partial<NodeState>) => void
  onToggle: (id: string) => void
  onUploadFile?: (id: string, category: 'demand' | 'pv', file: File) => void | Promise<void>
}

// ── Field config per node kind ────────────────────────────────────────────────
const FIELDS: Partial<Record<EnergyNodeKind, FieldDef[]>> = {
  pvNode: [],
  bessNode: ASSET_FIELDS.bessNode,
  heatPumpNode: ASSET_FIELDS.heatPumpNode,
  boilerNode: ASSET_FIELDS.boilerNode,
  electricityDemandNode: ASSET_FIELDS.electricityDemandNode,
}

function defaultNodeState(): NodeState {
  return {
    enabled: true,
    capacity_kw: 0,
    efficiency: 1,
    storage_kwh: 0,
    description: '',
    label: '',
    pv_factor: 1,
    battery_scale: 1,
    battery_rate: 0,
    battery_use: 100,
    soc_min: 20,
    soc_max: 90,
    initial_soc: 50,
    end_soc: 50,
    ramp_rate_kw: 0,
    cycle_limit_per_day: 1,
    charge_efficiency: 95,
    discharge_efficiency: 95,
    power_contract_kw: 0,
  }
}

function getFieldValue(state: NodeState, key: NumericNodeStateKey): number {
  return state[key] ?? defaultNodeState()[key] ?? 0
}

const KIND_LABEL: Record<EnergyNodeKind, string> = {
  gridNode: 'Electricity Grid',
  transformerNode: 'Transformer',
  feederNode: 'Feeder',
  buildingNode: 'Building',
  busBarNode: 'MV Bus Bar',
  zoneBoundaryNode: 'Zone',
  textNoteNode: 'Text Note',
  highlightNode: 'Highlight',
  pvNode: 'Solar PV',
  bessNode: 'Battery (BESS)',
  heatPumpNode: 'Heat Pump',
  boilerNode: 'Boiler',
  electricityDemandNode: 'Electricity Demand',
  heatDemandNode: 'Heat Demand',
  lecNode: 'Energy Community',
  tapNode: 'Tap Point',
}

const KIND_COLOR: Record<EnergyNodeKind, string> = {
  gridNode:             'bg-(--node-grid)',
  transformerNode:      'bg-(--node-grid)',
  feederNode:           'bg-(--success-solid)',
  buildingNode:         'bg-(--interactive-primary-bg)',
  busBarNode:           'bg-(--node-grid)',
  zoneBoundaryNode:     'bg-(--node-grid)',
  textNoteNode:         'bg-(--node-grid)',
  highlightNode:        'bg-(--warning-solid)',
  pvNode:               'bg-(--node-pv)',
  bessNode:             'bg-(--node-bess)',
  heatPumpNode:         'bg-(--node-heat-pump)',
  boilerNode:           'bg-(--node-boiler)',
  electricityDemandNode:'bg-(--node-elec-demand)',
  heatDemandNode:       'bg-(--node-heat-demand)',
  lecNode:              'bg-(--success-solid)',
  tapNode:              'bg-(--node-grid)',
}

const KIND_ICON: Record<EnergyNodeKind, ReactNode> = {
  gridNode: <Zap className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  transformerNode: <Cable className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  feederNode: <GitBranch className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  buildingNode: <Building2 className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  busBarNode: <Cable className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  zoneBoundaryNode: <Square className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  textNoteNode: <Type className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  highlightNode: <Square className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  pvNode: <SolarPanel className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  bessNode: <BatteryCharging className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  heatPumpNode: <CarFront className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  boilerNode: <Flame className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  electricityDemandNode: <Zap className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  heatDemandNode: <Flame className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  lecNode: <Network className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
  tapNode: <Cable className="h-4 w-4 text-(--interactive-primary-text)" strokeWidth={1.8} />,
}

export function PropertiesPanel({
  nodeId,
  nodeKind,
  nodeLabel,
  state,
  onClose,
  onChange,
  onToggle,
  onUploadFile,
}: PropertiesPanelProps) {
  const fields = FIELDS[nodeKind] ?? []
  const [isRenaming, setIsRenaming] = useState(false)
  const [draftLabel, setDraftLabel] = useState(nodeLabel)
  const [isExpanded, setIsExpanded] = useState(false)
  // Track the previous nodeId so we can reset rename state when the selected
  // node changes without calling setState inside a useEffect.
  const [prevNodeId, setPrevNodeId] = useState(nodeId)
  if (prevNodeId !== nodeId) {
    setPrevNodeId(nodeId)
    setDraftLabel(nodeLabel)
    setIsRenaming(false)
    setIsExpanded(false)
  }
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const [showScrollHint, setShowScrollHint] = useState(false)
  const uploadConfig: Partial<Record<EnergyNodeKind, { label: string; button: string }>> = {
    pvNode: { label: 'PV File', button: 'Upload CSV' },
    electricityDemandNode: { label: 'Upload Demand File', button: 'Upload CSV' },
  }
  const uploadSection = uploadConfig[nodeKind]
  const uploadValue =
    nodeKind === 'pvNode'
      ? state.pv_file_name
      : nodeKind === 'electricityDemandNode'
        ? state.demand_profile_file_name
        : undefined

  useEffect(() => {
    const element = scrollRef.current
    if (!element) return

    function updateScrollHint() {
      const current = scrollRef.current
      if (!current) return
      const remaining = current.scrollHeight - current.scrollTop - current.clientHeight
      const overflow = current.scrollHeight - current.clientHeight > 12
      setShowScrollHint(isExpanded && overflow && remaining > 12)
    }

    updateScrollHint()
    element.addEventListener('scroll', updateScrollHint)
    window.addEventListener('resize', updateScrollHint)

    return () => {
      element.removeEventListener('scroll', updateScrollHint)
      window.removeEventListener('resize', updateScrollHint)
    }
  }, [nodeId, fields.length, isExpanded])

  function handleFieldChange(key: NumericNodeStateKey, raw: string) {
    const parsed = parseFloat(raw)
    if (isNaN(parsed)) return
    onChange(nodeId, { [key]: parsed })
  }

  function handleRenameSave() {
    const nextLabel = draftLabel.trim()
    if (!nextLabel) {
      setDraftLabel(nodeLabel)
      setIsRenaming(false)
      return
    }
    onChange(nodeId, { label: nextLabel })
    setIsRenaming(false)
  }

  // The first rows are always shown; the rest (and the upload row when it doesn't fit) grow in on "More".
  const pinnedFields = fields.slice(0, COLLAPSED_PANEL_VISIBLE_ROWS)
  const extraFields = fields.slice(COLLAPSED_PANEL_VISIBLE_ROWS)
  const uploadPinned = fields.length < COLLAPSED_PANEL_VISIBLE_ROWS

  const renderField = (f: FieldDef) => {
    const inputId = `${nodeId}-${f.key}`
    return (
      <div key={f.key} className="flex flex-col gap-1">
        <Field orientation="horizontal" className="gap-3">
          <FieldLabel htmlFor={inputId} className="min-w-0">{f.label}</FieldLabel>
          <Input
            id={inputId}
            type="number"
            stepper
            inputSize="sm"
            unit={f.unit || undefined}
            min={f.min}
            max={f.max}
            step={f.step}
            value={getFieldValue(state, f.key)}
            onChange={(e) => handleFieldChange(f.key, e.target.value)}
            className="w-36 shrink-0"
          />
        </Field>
        {f.hint ? <FieldDescription>{f.hint}</FieldDescription> : null}
      </div>
    )
  }

  const uploadRow = uploadSection ? (
    <Field orientation="horizontal" className="gap-3">
      <Text size="sm" weight="medium" className="min-w-0 truncate">{uploadSection.label}</Text>
      <FileUpload
        variant="button"
        accept=".csv,text/csv"
        inputLabel={uploadSection.label}
        onSelect={(file) => {
          const category = nodeKind === 'pvNode' ? 'pv' : 'demand'
          void onUploadFile?.(nodeId, category, file)
        }}
        buttonVariant="outline"
        buttonSize="sm"
        className="min-w-0 max-w-40"
      >
        <Text as="span" size="sm" mono={Boolean(uploadValue)} truncate>{uploadValue || uploadSection.button}</Text>
      </FileUpload>
    </Field>
  ) : null
  const totalRows = fields.length + (uploadSection ? 1 : 0)
  const hasHiddenContent = totalRows > COLLAPSED_PANEL_VISIBLE_ROWS

  return (
    <aside className={getEditorSidePanelClass({ expanded: isExpanded })}>
      <div className="sticky top-0 z-10 shrink-0 border-b border-(--border-subtle) bg-(--surface-bg)">
        <div className="flex items-center px-3 pb-3 pt-3">
          <div className={cn('mr-2 flex h-7 w-7 shrink-0 items-center justify-center rounded-token-sm', KIND_COLOR[nodeKind], !state.enabled && 'opacity-40')}>
            {KIND_ICON[nodeKind]}
          </div>
          <div className="min-w-0 grow">
            {isRenaming ? (
              <Input
                value={draftLabel}
                onChange={(event) => setDraftLabel(event.target.value)}
                onBlur={handleRenameSave}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') {
                    event.preventDefault()
                    handleRenameSave()
                  }
                  if (event.key === 'Escape') {
                    setDraftLabel(nodeLabel)
                    setIsRenaming(false)
                  }
                }}
                autoFocus
                className="h-7 min-h-7 w-full rounded-token-sm border-transparent bg-transparent px-1 text-lg font-semibold text-(--text-default) shadow-none"
                aria-label="Rename component"
              />
            ) : (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => {
                  setDraftLabel(nodeLabel)
                  setIsRenaming(true)
                }}
                className="h-7 w-full justify-start truncate rounded-token-sm px-1 text-left text-lg font-semibold text-(--text-default) hover:bg-(--surface-subtle)"
                aria-label={`Rename ${nodeLabel}`}
               
              >
                {nodeLabel}
              </Button>
            )}
          </div>
          {!state.enabled && !isRenaming ? (
            <Badge size="sm" className="mx-1.5 shrink-0">Off</Badge>
          ) : null}
          <div className="flex shrink-0 items-center text-(--text-soft)">
            {isRenaming ? (
              <Button
                type="button"
                onMouseDown={(event) => event.preventDefault()}
                onClick={handleRenameSave}
                variant="ghost"
                size="icon"
                className="mr-1 h-6 w-6 shrink-0 rounded-token-sm"
                aria-label="Save component name"
               
              >
                <Check size={14} />
              </Button>
            ) : (
              <Button
                type="button"
                onClick={() => {
                  setDraftLabel(nodeLabel)
                  setIsRenaming(true)
                }}
                variant="ghost"
                size="icon"
                className="mr-1 h-6 w-6 shrink-0 rounded-token-sm"
                aria-label="Edit component name"
               
              >
                <Pencil size={14} />
              </Button>
            )}
            <Button
              type="button"
              onClick={() => onToggle(nodeId)}
              variant="ghost"
              size="icon"
              className="mr-1 h-6 w-6 shrink-0 rounded-token-sm"
              aria-label={state.enabled ? 'Disable component' : 'Enable component'}
             
            >
              <Power size={14} />
            </Button>
            <div className="mr-2 h-3.5 w-px bg-(--border-subtle)" aria-hidden="true" />
            <Button
              type="button"
              onClick={onClose}
              variant="ghost"
              size="icon"
              className="h-6 w-6 rounded-full"
              aria-label="Close properties"
             
            >
              <X size={14} />
            </Button>
          </div>
        </div>
        <div className="px-3 pb-3 pt-1">
          <Textarea
            value={state.description ?? `${KIND_LABEL[nodeKind]} parameters and operating assumptions for this component.`}
            onChange={(event: ChangeEvent<HTMLTextAreaElement>) => onChange(nodeId, { description: event.target.value })}
            placeholder="Add description..."
            className="min-h-[48px] resize-none whitespace-pre-wrap rounded-token-sm border-transparent bg-(--surface-subtle) px-2 py-1.5 text-sm leading-[18px] text-(--text-soft) shadow-none"
            rows={2}
            aria-label="Node description"
          />
        </div>
      </div>
      <div
        ref={scrollRef}
        className={cn('flex flex-1 flex-col gap-3 px-5 pb-4 pt-3', isExpanded && 'overflow-y-auto')}
      >
        {pinnedFields.map(renderField)}
        {uploadPinned ? uploadRow : null}

        {hasHiddenContent ? (
          <Collapse open={isExpanded} className="-mt-3" innerClassName="-mx-1 -mb-1 flex flex-col gap-3 px-1 pb-1 pt-3">
            {extraFields.map(renderField)}
            {uploadPinned ? null : uploadRow}
          </Collapse>
        ) : null}

      </div>
      <div
        className={cn(
          'absolute inset-x-0 bottom-9',
          PANEL_BOTTOM_FADE_CLASS,
          showScrollHint ? 'opacity-100' : 'opacity-0',
        )}
        aria-hidden="true"
      />
      {hasHiddenContent ? (
        <div className="shrink-0 px-3 pb-2">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => setIsExpanded((current) => !current)}
            className={PANEL_MORE_BUTTON_CLASS}
           
          >
            {isExpanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
            <Text size="sm">{isExpanded ? 'Less' : 'More'}</Text>
          </Button>
        </div>
      ) : null}
    </aside>
  );
}
