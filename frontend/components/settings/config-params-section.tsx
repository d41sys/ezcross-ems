'use client'

import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react'
import {
  Check,
  Pencil,
  RotateCcw,
  Settings,
  SlidersHorizontal,
  X,
} from '@/components/ui/solar-icons'
import {
  Alert,
  Badge,
  Button,
  EmptyState,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
  SkeletonTable,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
  Toolbar,
  ToolbarFilters,
  ToolbarSearch,
  useToast,
} from '@/components/ui'
import { deleteConfigParam, getConfigParams, updateConfigParam } from '@/lib/api'
import type { ConfigParameterRead } from '@/lib/api'

// ─── Types ────────────────────────────────────────────────────────────────────

interface Props {
  token: string
  workspaceId: number | null
  /** Anchor id (the settings page scrolls to it). */
  id?: string
  className?: string
}

type SaveState = 'idle' | 'saving' | 'saved' | 'error'

interface RowState {
  editing: boolean
  draftValue: string
  saveState: SaveState
}

type RowAction =
  | { type: 'START_EDIT'; initial: string }
  | { type: 'CHANGE'; value: string }
  | { type: 'CANCEL' }
  | { type: 'SAVE_START' }
  | { type: 'SAVE_OK' }
  | { type: 'SAVE_ERR' }

function rowReducer(state: RowState, action: RowAction): RowState {
  switch (action.type) {
    case 'START_EDIT':
      return { editing: true, draftValue: action.initial, saveState: 'idle' }
    case 'CHANGE':
      return { ...state, draftValue: action.value }
    case 'CANCEL':
      return { editing: false, draftValue: '', saveState: 'idle' }
    case 'SAVE_START':
      return { ...state, saveState: 'saving' }
    case 'SAVE_OK':
      return { editing: false, draftValue: '', saveState: 'saved' }
    case 'SAVE_ERR':
      return { ...state, saveState: 'error' }
    default:
      return state
  }
}

// ─── Helper functions ────────────────────────────────────────────────────────

function valueToString(value: unknown): string {
  if (value === null || value === undefined) return ''
  return String(value)
}

function inferType(value: unknown): 'boolean' | 'number' | 'string' {
  if (typeof value === 'boolean') return 'boolean'
  if (typeof value === 'number') return 'number'
  return 'string'
}

function parseValue(raw: string, type: 'boolean' | 'number' | 'string'): unknown {
  if (type === 'boolean') return raw === 'true'
  if (type === 'number') {
    const n = parseFloat(raw)
    return isNaN(n) ? raw : n
  }
  return raw
}

// ─── Single editable param row ────────────────────────────────────────────────

interface ParamRowProps {
  param: ConfigParameterRead
  token: string
  workspaceId: number | null
  onUpdated: (updated: ConfigParameterRead) => void
  onRemoved: (key: string) => void
}

function ParamRow({ param, token, workspaceId, onUpdated, onRemoved }: ParamRowProps) {
  const [state, dispatch] = useReducer(rowReducer, {
    editing: false,
    draftValue: '',
    saveState: 'idle',
  })
  const { toast } = useToast()
  const inputRef = useRef<HTMLInputElement>(null)

  const dot = param.key.indexOf('.')
  const namespace = dot >= 0 ? param.key.slice(0, dot) : 'global'
  const displayKey = dot >= 0 ? param.key.slice(dot + 1) : param.key

  const valueType = inferType(param.value_json)

  const handleStartEdit = useCallback(() => {
    dispatch({ type: 'START_EDIT', initial: valueToString(param.value_json) })
    setTimeout(() => inputRef.current?.focus(), 0)
  }, [param.value_json])

  const handleCancel = useCallback(() => {
    dispatch({ type: 'CANCEL' })
  }, [])

  const handleSave = useCallback(async () => {
    dispatch({ type: 'SAVE_START' })
    try {
      if (state.draftValue.trim() === '') {
        await deleteConfigParam(token, param.key, 'workspace', workspaceId ?? undefined)
        onRemoved(param.key)
        toast('success', `${displayKey} uses the global default again`)
        return
      }
      const coerced = parseValue(state.draftValue, valueType)
      const updated = await updateConfigParam(
        token,
        param.key,
        coerced,
        'workspace',
        workspaceId ?? undefined,
      )
      dispatch({ type: 'SAVE_OK' })
      onUpdated(updated)
      toast('success', `Saved ${displayKey}`)
    } catch (err) {
      dispatch({ type: 'SAVE_ERR' })
      toast('error', err instanceof Error ? err.message : 'Failed to save parameter')
    }
  }, [state.draftValue, valueType, token, param.key, workspaceId, onUpdated, onRemoved, displayKey, toast])

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (e.key === 'Enter') void handleSave()
      if (e.key === 'Escape') handleCancel()
    },
    [handleSave, handleCancel],
  )

  const handleBoolToggle = useCallback(async () => {
    const newVal = !param.value_json
    dispatch({ type: 'SAVE_START' })
    try {
      const updated = await updateConfigParam(
        token,
        param.key,
        newVal,
        'workspace',
        workspaceId ?? undefined,
      )
      dispatch({ type: 'SAVE_OK' })
      onUpdated(updated)
      toast('success', `Saved ${displayKey}`)
    } catch (err) {
      dispatch({ type: 'SAVE_ERR' })
      toast('error', err instanceof Error ? err.message : 'Failed to save parameter')
    }
  }, [param.value_json, token, param.key, workspaceId, onUpdated, displayKey, toast])

  return (
    <TableRow>
      <TableCell className="min-w-48">
        <div className="flex min-w-0 items-center gap-1.5">
          <Badge variant="neutral" size="xs" mono className="shrink-0">
            {namespace}
          </Badge>
          <Text mono size="sm" weight="medium" truncate>
            {displayKey}
          </Text>
        </div>
      </TableCell>

      <TableCell wrap className="min-w-56">
        <Text size="xs" tone="muted" leading="relaxed">
          {param.description || '—'}
        </Text>
      </TableCell>

      <TableCell className="min-w-36">
        {valueType === 'boolean' ? (
          <div className="flex items-center gap-2">
            <Switch
              checked={Boolean(param.value_json)}
              onCheckedChange={() => void handleBoolToggle()}
              disabled={state.saveState === 'saving'}
              aria-label={`Toggle ${displayKey}`}
            />
            <Text size="xs" mono tone={param.value_json ? 'default' : 'muted'}>
              {param.value_json ? 'true' : 'false'}
            </Text>
          </div>
        ) : state.editing ? (
          <Input
            ref={inputRef}
            type={valueType === 'number' ? 'number' : 'text'}
            inputSize="sm"
            value={state.draftValue}
            onChange={(e) => dispatch({ type: 'CHANGE', value: e.target.value })}
            onKeyDown={handleKeyDown}
            disabled={state.saveState === 'saving'}
            aria-label={`Edit ${displayKey}`}
            className="w-32 font-mono"
          />
        ) : (
          <div className="flex items-center gap-2">
            <Text
              mono
              size="sm"
              tone={param.value_json !== null && param.value_json !== undefined ? 'default' : 'muted'}
              aria-label={`Value: ${valueToString(param.value_json)}`}
            >
              {valueToString(param.value_json) || 'global'}
            </Text>
            {state.saveState === 'saved' && (
              <Check className="size-3.5 text-(--accent-text)" aria-hidden="true" />
            )}
          </div>
        )}
      </TableCell>

      <TableCell className="w-24">
        {valueType !== 'boolean' && (
          <div className="flex items-center justify-end gap-1">
            {state.editing ? (
              <>
                <Button
                  type="button"
                  onClick={() => void handleSave()}
                  aria-label="Confirm edit"
                  variant="ghost"
                  size="icon-sm"
                  loading={state.saveState === 'saving'}
                  className="text-(--accent-text)"
                >
                  <Check aria-hidden="true" />
                </Button>
                <Button
                  type="button"
                  onClick={handleCancel}
                  aria-label="Cancel edit"
                  variant="ghost"
                  size="icon-sm"
                >
                  <X aria-hidden="true" />
                </Button>
              </>
            ) : (
              <Button
                type="button"
                onClick={handleStartEdit}
                aria-label={`Edit ${displayKey}`}
                variant="ghost"
                size="icon-sm"
              >
                <Pencil aria-hidden="true" />
              </Button>
            )}
          </div>
        )}
      </TableCell>
    </TableRow>
  )
}


// ─── Main section component ───────────────────────────────────────────────────

export function ConfigParamsSection({ token, workspaceId, id, className }: Props) {
  const [params, setParams] = useState<ConfigParameterRead[]>([])
  const [loading, setLoading] = useState(false)
  const [fetchError, setFetchError] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [selectedNamespace, setSelectedNamespace] = useState<string>('all')
  const { toast } = useToast()

  const [reloadKey, setReloadKey] = useState(0)
  const load = useCallback(() => {
    if (workspaceId === null) return
    setLoading(true)
    setFetchError(null)
    setReloadKey((k) => k + 1)
  }, [workspaceId])

  useEffect(() => {
    if (workspaceId === null) return
    let cancelled = false
    ;(async () => {
      await Promise.resolve()
      if (cancelled) return
      setLoading(true)
      setFetchError(null)
      try {
        const data = await getConfigParams(token, 'workspace', workspaceId)
        if (!cancelled) setParams(data)
      } catch (err) {
        if (!cancelled) {
          const msg = err instanceof Error ? err.message : 'Failed to load configuration'
          setFetchError(msg)
          toast('error', msg)
        }
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [token, workspaceId, toast, reloadKey])

  const handleUpdated = useCallback((updated: ConfigParameterRead) => {
    setParams((prev) =>
      prev.some((p) => p.key === updated.key)
        ? prev.map((p) => (p.key === updated.key ? updated : p))
        : [...prev, updated],
    )
  }, [])

  const handleRemoved = useCallback((key: string) => {
    setParams((prev) => prev.filter((p) => p.key !== key))
  }, [])

  const namespaces = useMemo(() => {
    const set = new Set<string>()
    for (const p of params) {
      const dot = p.key.indexOf('.')
      set.add(dot >= 0 ? p.key.slice(0, dot) : 'global')
    }
    return Array.from(set).sort()
  }, [params])

  const filteredParams = useMemo(() => {
    const query = search.trim().toLowerCase()
    return params.filter((p) => {
      const dot = p.key.indexOf('.')
      const ns = dot >= 0 ? p.key.slice(0, dot) : 'global'
      if (selectedNamespace !== 'all' && ns !== selectedNamespace) return false
      if (!query) return true
      return (
        p.key.toLowerCase().includes(query) ||
        (p.description?.toLowerCase().includes(query) ?? false)
      )
    })
  }, [params, search, selectedNamespace])

  return (
    <Card as="section" id={id} className={className}>
      <CardHeader>
        <CardTitle>Configuration parameters</CardTitle>
        <CardDescription>
          Workspace-level overrides. Leave blank to inherit global defaults.
        </CardDescription>
      </CardHeader>

      <CardContent className="space-y-4">
        {/* No workspace selected */}
        {workspaceId === null && (
          <EmptyState
            variant="plain"
            size="compact"
            icon={<Settings className="size-5 text-(--text-muted)" aria-hidden="true" />}
            title="No workspace selected"
            description="Select a workspace to view and edit configuration parameters."
          />
        )}

        {/* Loading */}
        {workspaceId !== null && loading && (
          <div role="status" aria-label="Loading configuration parameters">
            <SkeletonTable rows={4} columns={4} />
          </div>
        )}

        {/* Fetch Error */}
        {workspaceId !== null && !loading && fetchError && (
          <Alert
            variant="danger"
            description={fetchError}
            action={
              <Button type="button" variant="ghost" size="sm" onClick={() => void load()}>
                <RotateCcw aria-hidden="true" />
                Try again
              </Button>
            }
          />
        )}

        {/* Empty workspace overrides */}
        {workspaceId !== null && !loading && !fetchError && params.length === 0 && (
          <EmptyState
            variant="plain"
            size="compact"
            icon={<SlidersHorizontal className="size-5 text-(--text-muted)" aria-hidden="true" />}
            title="No workspace overrides"
            description="All parameters are currently inheriting their global defaults."
          />
        )}

        {/* Param Table with Toolbar */}
        {workspaceId !== null && !loading && !fetchError && params.length > 0 && (
          <div className="flex flex-col gap-3">
            <Toolbar className="justify-between">
              <ToolbarSearch
                value={search}
                onValueChange={setSearch}
                placeholder="Search parameters…"
                className="max-w-xs"
              />

              <ToolbarFilters>
                {namespaces.length > 1 && (
                  <Select
                    value={selectedNamespace}
                    onValueChange={setSelectedNamespace}
                  >
                    <SelectTrigger aria-label="Filter by namespace" className="w-36">
                      <SelectValue placeholder="All namespaces" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectGroup>
                        <SelectItem value="all">All namespaces</SelectItem>
                        {namespaces.map((ns) => (
                          <SelectItem key={ns} value={ns}>
                            {ns}
                          </SelectItem>
                        ))}
                      </SelectGroup>
                    </SelectContent>
                  </Select>
                )}
              </ToolbarFilters>
            </Toolbar>

            {filteredParams.length === 0 ? (
              <EmptyState
                variant="plain"
                size="compact"
                title="No matching parameters"
                description="Try adjusting your search query or namespace filter."
              />
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Parameter</TableHead>
                    <TableHead>Description</TableHead>
                    <TableHead>Override value</TableHead>
                    <TableHead className="w-24">
                      <Text as="span" className="sr-only">
                        Actions
                      </Text>
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredParams.map((param) => (
                    <ParamRow
                      key={param.key}
                      param={param}
                      token={token}
                      workspaceId={workspaceId}
                      onUpdated={handleUpdated}
                      onRemoved={handleRemoved}
                    />
                  ))}
                </TableBody>
              </Table>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  )
}
