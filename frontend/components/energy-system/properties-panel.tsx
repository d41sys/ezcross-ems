'use client'

import { useEffect, useRef, useState, type ChangeEvent } from 'react'
import type { ReactNode } from 'react'
import {
  Badge,
  BoltWorkbenchIcon,
  BuildingEnvIcon,
  Button,
  CheckWorkbenchIcon,
  ChevronDownIcon,
  CloseWorkbenchIcon,
  Collapse,
  CommunityEnvIcon,
  EditWorkbenchIcon,
  EvChargerWorkbenchIcon,
  Field,
  FieldDescription,
  FieldLabel,
  FileUpload,
  FlameWorkbenchIcon,
  Input,
  NetworkViewIcon,
  PeakBatteryIcon,
  PlugWorkbenchIcon,
  PowerWorkbenchIcon,
  SunWorkbenchIcon,
  Text,
  Textarea,
  TextNoteWorkbenchIcon,
  ZoneSquareWorkbenchIcon,
} from '@/components/ui'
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
  gridNode: 'Electricity grid',
  transformerNode: 'Transformer',
  feederNode: 'Feeder',
  buildingNode: 'Building',
  busBarNode: 'MV bus bar',
  zoneBoundaryNode: 'Zone',
  textNoteNode: 'Text note',
  highlightNode: 'Highlight',
  pvNode: 'Solar PV',
  bessNode: 'Battery (BESS)',
  heatPumpNode: 'Heat pump',
  boilerNode: 'Boiler',
  electricityDemandNode: 'Electricity demand',
  heatDemandNode: 'Heat demand',
  lecNode: 'Energy community',
  tapNode: 'Tap point',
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
  gridNode: <BoltWorkbenchIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  transformerNode: <PlugWorkbenchIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  feederNode: <NetworkViewIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  buildingNode: <BuildingEnvIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  busBarNode: <PlugWorkbenchIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  zoneBoundaryNode: <ZoneSquareWorkbenchIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  textNoteNode: <TextNoteWorkbenchIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  highlightNode: <ZoneSquareWorkbenchIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  pvNode: <SunWorkbenchIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  bessNode: <PeakBatteryIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  heatPumpNode: <EvChargerWorkbenchIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  boilerNode: <FlameWorkbenchIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  electricityDemandNode: <BoltWorkbenchIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  heatDemandNode: <FlameWorkbenchIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  lecNode: <CommunityEnvIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
  tapNode: <PlugWorkbenchIcon className="size-4 text-(--interactive-primary-text)" aria-hidden="true" />,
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
    pvNode: { label: 'PV file', button: 'Upload CSV' },
    electricityDemandNode: { label: 'Upload demand file', button: 'Upload CSV' },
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
    element.addEventListener('scroll', updateScrollHint, { passive: true })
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
        <div className="flex items-center px-3.5 py-3">
          <div className={cn('mr-2.5 flex size-7 shrink-0 items-center justify-center rounded-md', KIND_COLOR[nodeKind], !state.enabled && 'opacity-40')}>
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
                className="h-7 min-h-7 w-full rounded-[6px] border-transparent bg-transparent px-1 text-sm font-semibold text-(--text-default) shadow-none"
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
                className="h-7 w-full min-w-0 justify-start rounded-[6px] px-1 text-left text-sm font-semibold text-(--text-default) hover:bg-(--surface-subtle) active:scale-100"
                aria-label={`Rename ${nodeLabel}`}
              >
                <span className="truncate">{nodeLabel}</span>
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
                className="mr-1 size-6 shrink-0 rounded-[6px] [&_svg]:size-3.5"
                aria-label="Save component name"
              >
                <CheckWorkbenchIcon aria-hidden="true" />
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
                className="mr-1 size-6 shrink-0 rounded-[6px] [&_svg]:size-3.5"
                aria-label="Edit component name"
              >
                <EditWorkbenchIcon aria-hidden="true" />
              </Button>
            )}
            <Button
              type="button"
              onClick={() => onToggle(nodeId)}
              variant="ghost"
              size="icon"
              className="mr-1 size-6 shrink-0 rounded-[6px] [&_svg]:size-3.5"
              aria-label={state.enabled ? 'Disable component' : 'Enable component'}
            >
              <PowerWorkbenchIcon aria-hidden="true" />
            </Button>
            <div className="mx-1 h-3.5 w-px bg-(--border-subtle)" aria-hidden="true" />
            <Button
              type="button"
              onClick={onClose}
              variant="ghost"
              size="icon"
              className="size-6 rounded-[6px] [&_svg]:size-3.5"
              aria-label="Close properties"
            >
              <CloseWorkbenchIcon aria-hidden="true" />
            </Button>
          </div>
        </div>
        <div className="px-3.5 pt-0.5 pb-3">
          <Textarea
            value={state.description ?? `${KIND_LABEL[nodeKind]} parameters and operating assumptions for this component.`}
            onChange={(event: ChangeEvent<HTMLTextAreaElement>) => onChange(nodeId, { description: event.target.value })}
            placeholder="Add description..."
            className="min-h-[48px] resize-none whitespace-pre-wrap rounded-md border-transparent bg-(--surface-subtle) px-2.5 py-1.5 text-xs leading-[18px] text-(--text-soft) shadow-none"
            rows={2}
            aria-label="Node description"
          />
        </div>
      </div>
      <div
        ref={scrollRef}
        className={cn('flex flex-1 flex-col gap-3 px-3.5 py-3', isExpanded && 'overflow-y-auto')}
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
        <div className="shrink-0 px-3.5 pb-2.5">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => setIsExpanded((current) => !current)}
            className={PANEL_MORE_BUTTON_CLASS}
          >
            <ChevronDownIcon
              aria-hidden="true"
              className={cn(
                'size-3.5 transition-transform duration-150 ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none',
                isExpanded && 'rotate-180',
              )}
            />
            <Text size="xs">{isExpanded ? 'Less' : 'More'}</Text>
          </Button>
        </div>
      ) : null}
    </aside>
  );
}
