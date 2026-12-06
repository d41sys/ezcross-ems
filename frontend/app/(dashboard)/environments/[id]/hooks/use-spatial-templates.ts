'use client'

import { useCallback, useState } from 'react'
import {
  createBuilding,
  updateEnvironment,
  type Asset,
  type Building,
  type Environment,
} from '@/lib/api'
import type { GridCanvasState } from '@/lib/environment-metadata'
import type { SpatialTemplate } from '@/types/environment-metadata'

const APPLY_TEMPLATE_CENTER = { x: 300, y: 400 }

interface SpatialTemplatesArgs {
  token: string
  env: Environment | null
  buildings: Building[]
  assets: Asset[]
  gridCanvasState: GridCanvasState | null
  setEnv: React.Dispatch<React.SetStateAction<Environment | null>>
  setBuildings: React.Dispatch<React.SetStateAction<Building[]>>
  commitGridCanvasUpdate: (updater: (prev: GridCanvasState) => GridCanvasState) => void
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
  commitGridCanvasUpdate,
}: SpatialTemplatesArgs) {
  const [pendingTemplateSave, setPendingTemplateSave] = useState<string[] | null>(null)
  const [editingTemplate, setEditingTemplate] = useState<SpatialTemplate | null>(null)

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
      const nodeIds = pendingTemplateSave

      const allPositions: Record<string, { x: number; y: number }> = {
        ...gridCanvasState.nodePositions,
        ...gridCanvasState.buildingNodePositions,
      }

      let cx = 0
      let cy = 0
      let count = 0
      for (const id of nodeIds) {
        const pos = allPositions[id]
        if (pos) {
          cx += pos.x
          cy += pos.y
          count++
        }
      }
      if (count > 0) {
        cx /= count
        cy /= count
      }

      const selectedBuildings = nodeIds
        .filter((id) => id.startsWith('building-'))
        .map((id) => {
          const buildingId = Number(id.slice('building-'.length))
          const building = buildings.find((b) => b.id === buildingId)
          const buildingAssets = assets.filter((a) => a.building_id === buildingId)
          const pos = allPositions[id] ?? { x: 0, y: 0 }
          return {
            building_type: building?.building_type ?? 'RESIDENTIAL',
            relative_position: { x: pos.x - cx, y: pos.y - cy },
            assets: buildingAssets.map((a) => ({
              asset_type: a.asset_type,
              capacity_kw: a.capacity_kw,
              ...(a.storage_kwh != null ? { storage_kwh: a.storage_kwh } : {}),
            })),
          }
        })

      const selectedSet = new Set(nodeIds)
      const connections = gridCanvasState.customEdges
        .filter((e) => selectedSet.has(e.source) && selectedSet.has(e.target))
        .map((e) => ({
          source_index: nodeIds.indexOf(e.source),
          target_index: nodeIds.indexOf(e.target),
        }))
        .filter((c) => c.source_index >= 0 && c.target_index >= 0)

      const template: SpatialTemplate = {
        id: `tmpl-${Date.now()}`,
        name,
        category: 'building',
        created_at: new Date().toISOString(),
        buildings: selectedBuildings,
        connections,
      }

      const nextMetadata = {
        ...(env.metadata ?? {}),
        saved_templates: [...readSavedTemplates(env), template],
      }
      setEnv((prev) => (prev ? { ...prev, metadata: nextMetadata } : prev))
      void updateEnvironment(token, env.id, { metadata: nextMetadata })
      setPendingTemplateSave(null)
    },
    [assets, buildings, env, gridCanvasState, pendingTemplateSave, setEnv, token],
  )

  const applyTemplate = useCallback(
    async (template: SpatialTemplate) => {
      if (!env || !gridCanvasState) return

      const created = await Promise.all(
        template.buildings.map(async (tb, i) => {
          const newBuilding = await createBuilding(token, env.id, {
            name: `${template.name} ${i + 1}`,
            building_type: tb.building_type,
            floor_area_m2: 100,
            connected_to_network: true,
          })
          return {
            building: newBuilding,
            position: {
              x: APPLY_TEMPLATE_CENTER.x + tb.relative_position.x,
              y: APPLY_TEMPLATE_CENTER.y + tb.relative_position.y,
            },
          }
        }),
      )

      setBuildings((prev) => [...prev, ...created.map((entry) => entry.building)])
      commitGridCanvasUpdate((prev) => ({
        ...prev,
        buildingNodePositions: {
          ...prev.buildingNodePositions,
          ...Object.fromEntries(
            created.map((entry) => [`building-${entry.building.id}`, entry.position]),
          ),
        },
      }))
    },
    [commitGridCanvasUpdate, env, gridCanvasState, setBuildings, token],
  )

  const deleteTemplate = useCallback(
    (templateId: string) => {
      if (!env) return
      const nextMetadata = {
        ...(env.metadata ?? {}),
        saved_templates: readSavedTemplates(env).filter((t) => t.id !== templateId),
      }
      setEnv((prev) => (prev ? { ...prev, metadata: nextMetadata } : prev))
      void updateEnvironment(token, env.id, { metadata: nextMetadata })
    },
    [env, setEnv, token],
  )

  const confirmEditTemplate = useCallback(
    (id: string, name: string, category: 'building' | 'layout') => {
      if (!env) return
      const current = readSavedTemplates(env)
      const nextTemplates = current.map((t) =>
        t.id === id ? { ...t, name, category } : t,
      )
      const nextMetadata = {
        ...(env.metadata ?? {}),
        saved_templates: nextTemplates,
      }
      setEnv((prev) => (prev ? { ...prev, metadata: nextMetadata } : prev))
      void updateEnvironment(token, env.id, { metadata: nextMetadata })
      setEditingTemplate(null)
    },
    [env, setEnv, token],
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
