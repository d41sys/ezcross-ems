'use client'

import { useCallback, useState } from 'react'
import {
  createAsset,
  createBuilding,
  updateEnvironment,
  type Asset,
  type Building,
  type Environment,
} from '@/lib/api'
import type { GridCanvasState } from '@/lib/environment-metadata'
import { getAssetDefinition } from '@/lib/asset-definitions'
import { calculateDistance } from '@/lib/spatial-utils'
import type { SpatialTemplate } from '@/types/environment-metadata'
import { drawnPositions } from './use-grid-canvas'

const APPLY_TEMPLATE_CENTER = { x: 300, y: 400 }

interface SpatialTemplatesArgs {
  token: string
  env: Environment | null
  buildings: Building[]
  assets: Asset[]
  gridCanvasState: GridCanvasState | null
  setEnv: React.Dispatch<React.SetStateAction<Environment | null>>
  setBuildings: React.Dispatch<React.SetStateAction<Building[]>>
  setAssets: React.Dispatch<React.SetStateAction<Asset[]>>
  commitGridCanvasUpdate: (updater: (prev: GridCanvasState) => GridCanvasState) => void
  onError: (message: string) => void
}

function readSavedTemplates(env: Environment | null): SpatialTemplate[] {
  return ((env?.metadata as Record<string, unknown> | undefined)?.saved_templates as SpatialTemplate[]) ?? []
}

/**
 * Save/apply/delete spatial templates. Owns the pending-save selection so the
 * confirm dialog can name the template before it is persisted to metadata.
 */
export function useSpatialTemplates({
  token,
  env,
  buildings,
  assets,
  gridCanvasState,
  setEnv,
  setBuildings,
  setAssets,
  commitGridCanvasUpdate,
  onError,
}: SpatialTemplatesArgs) {
  const [pendingTemplateSave, setPendingTemplateSave] = useState<string[] | null>(null)
  const [editingTemplate, setEditingTemplate] = useState<SpatialTemplate | null>(null)

  /** Shows the new list at once, and goes back to the stored one when it cannot be saved. */
  const storeTemplates = useCallback(
    async (next: SpatialTemplate[], failure: string) => {
      if (!env) return
      const show = (templates: SpatialTemplate[]) =>
        setEnv((prev) => (prev ? { ...prev, metadata: { ...(prev.metadata ?? {}), saved_templates: templates } } : prev))
      show(next)
      try {
        await updateEnvironment(token, env.id, { metadata: { ...(env.metadata ?? {}), saved_templates: next } })
      } catch {
        show(readSavedTemplates(env))
        onError(failure)
      }
    },
    [env, onError, setEnv, token],
  )

  const requestEditTemplate = useCallback((template: SpatialTemplate) => {
    setEditingTemplate(template)
  }, [])

  const requestSaveTemplate = useCallback((nodeIds: string[]) => {
    if (nodeIds.length < 1) return
    setPendingTemplateSave(nodeIds)
  }, [])

  const confirmSaveTemplate = useCallback(
    (name: string) => {
      if (!gridCanvasState || !env || !pendingTemplateSave || pendingTemplateSave.length < 1) return
      const allPositions = drawnPositions(buildings, gridCanvasState)
      // A template holds buildings only, so connections point into this list.
      const selected = buildings.filter((building) => pendingTemplateSave.includes(`building-${building.id}`))
      const nodeIds = selected.map((building) => `building-${building.id}`)
      const centre = {
        x: nodeIds.reduce((sum, id) => sum + allPositions[id].x, 0) / nodeIds.length,
        y: nodeIds.reduce((sum, id) => sum + allPositions[id].y, 0) / nodeIds.length,
      }

      const selectedBuildings = selected.map((building, index) => {
        const position = allPositions[nodeIds[index]]
        return {
          building_type: building.building_type,
          relative_position: { x: position.x - centre.x, y: position.y - centre.y },
          assets: assets
            .filter((asset) => asset.building_id === building.id)
            .map((asset) => ({
              asset_type: asset.asset_type,
              capacity_kw: asset.capacity_kw,
              ...(asset.storage_kwh != null ? { storage_kwh: asset.storage_kwh } : {}),
            })),
        }
      })

      const connections = gridCanvasState.customEdges
        .map((edge) => ({ source_index: nodeIds.indexOf(edge.source), target_index: nodeIds.indexOf(edge.target) }))
        .filter((connection) => connection.source_index >= 0 && connection.target_index >= 0)

      const template: SpatialTemplate = {
        id: `tmpl-${Date.now()}`,
        name,
        category: 'building',
        created_at: new Date().toISOString(),
        buildings: selectedBuildings,
        connections,
      }

      void storeTemplates([...readSavedTemplates(env), template], 'Could not save the template. Please try again.')
      setPendingTemplateSave(null)
    },
    [assets, buildings, env, gridCanvasState, pendingTemplateSave, storeTemplates],
  )

  const applyTemplate = useCallback(
    async (template: SpatialTemplate) => {
      if (!env || !gridCanvasState) return

      let failed = false
      const created = await Promise.all(
        template.buildings.map(async (tb, i) => {
          try {
            const building = await createBuilding(token, env.id, {
              name: `${template.name} ${i + 1}`,
              building_type: tb.building_type,
              floor_area_m2: 100,
              connected_to_network: true,
            })
            const results = await Promise.allSettled(
              tb.assets.map((asset) =>
                createAsset(token, {
                  ...asset,
                  name: getAssetDefinition(asset.asset_type)?.label ?? asset.asset_type,
                  building_id: building.id,
                }),
              ),
            )
            if (results.some((result) => result.status === 'rejected')) failed = true
            return {
              building,
              assets: results.flatMap((result) => (result.status === 'fulfilled' ? [result.value] : [])),
              position: {
                x: APPLY_TEMPLATE_CENTER.x + tb.relative_position.x,
                y: APPLY_TEMPLATE_CENTER.y + tb.relative_position.y,
              },
            }
          } catch {
            failed = true
            return null
          }
        }),
      )
      const added = created.filter((entry) => entry !== null)

      setBuildings((prev) => [...prev, ...added.map((entry) => entry.building)])
      setAssets((prev) => [...prev, ...added.flatMap((entry) => entry.assets)])
      const gridScale = gridCanvasState.grid_scale_meters || 10
      const edges = template.connections.flatMap(({ source_index, target_index }) => {
        const from = created[source_index]
        const to = created[target_index]
        if (!from || !to) return []
        const source = `building-${from.building.id}`
        const target = `building-${to.building.id}`
        return [{
          id: `custom-${source}-${target}`,
          source,
          sourceHandle: 'bottom',
          target,
          targetHandle: 'top',
          distance_meters: calculateDistance(from.position, to.position, gridScale),
        }]
      })
      commitGridCanvasUpdate((prev) => ({
        ...prev,
        buildingNodePositions: {
          ...prev.buildingNodePositions,
          ...Object.fromEntries(added.map((entry) => [`building-${entry.building.id}`, entry.position])),
        },
        customEdges: [...prev.customEdges, ...edges],
      }))
      if (failed) {
        onError(
          added.length === 0
            ? 'Could not apply the template. Please try again.'
            : 'Could not add everything in the template. Check the new buildings.',
        )
      }
    },
    [commitGridCanvasUpdate, env, gridCanvasState, onError, setAssets, setBuildings, token],
  )

  const deleteTemplate = useCallback(
    (templateId: string) => {
      if (!env) return
      void storeTemplates(
        readSavedTemplates(env).filter((t) => t.id !== templateId),
        'Could not delete the template. Please try again.',
      )
    },
    [env, storeTemplates],
  )

  const confirmEditTemplate = useCallback(
    (id: string, name: string, category: 'building' | 'layout') => {
      if (!env) return
      void storeTemplates(
        readSavedTemplates(env).map((t) => (t.id === id ? { ...t, name, category } : t)),
        'Could not save the template. Please try again.',
      )
      setEditingTemplate(null)
    },
    [env, storeTemplates],
  )

  return {
    pendingTemplateSave,
    setPendingTemplateSave,
    requestSaveTemplate,
    confirmSaveTemplate,
    applyTemplate,
    deleteTemplate,
    savedTemplates: readSavedTemplates(env),
    editingTemplate,
    requestEditTemplate,
    confirmEditTemplate,
    setEditingTemplate,
  }
}
