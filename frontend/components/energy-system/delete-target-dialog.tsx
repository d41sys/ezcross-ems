'use client'

import { useEffect, useState } from 'react'
import { ConfirmDialog } from '@/components/ui'
import { listEnvironmentSimulations } from '@/lib/api'
import type { EnvironmentSimulationResponse } from '@/lib/api/generated/contract'

export interface DeleteTarget {
  kind: 'building' | 'community' | 'environment'
  id: number
  name: string
}

interface DeleteTargetDialogProps {
  envId: number
  token: string
  target: DeleteTarget
  onClose: () => void
  /** Deletes the target; the dialog stays open until it settles. */
  onConfirm: () => Promise<void>
}

const COPY = {
  building: { label: 'Building', noun: 'building', rest: 'Its uploaded profiles are deleted too.' },
  community: { label: 'Energy community', noun: 'energy community', rest: 'Its buildings stay in the environment.' },
  environment: { label: 'Environment', noun: 'environment', rest: 'Its buildings, assets and monitoring runs are deleted too.' },
} as const

/** The server lists at most this many simulations, so a full list is not a count. */
const LIST_LIMIT = 1000

function belongsTo(sim: EnvironmentSimulationResponse, { kind, id }: DeleteTarget): boolean {
  if (kind === 'environment') return true
  return (kind === 'building' ? sim.building_id : sim.lec_id) === id
}

function experimentsSentence(count: number | 'counting' | 'unknown'): string {
  if (count === 'counting') return 'Counting its experiments…'
  if (count === 'unknown') return 'Its experiments could not be counted; all of them are deleted with their results.'
  if (count === 0) return 'It has no experiments.'
  return count === 1 ? '1 experiment is deleted with its results.' : `${count} experiments are deleted with their results.`
}

/** Asks before deleting something that takes stored experiments with it, and says how many. */
export function DeleteTargetDialog({ envId, token, target, onClose, onConfirm }: DeleteTargetDialogProps) {
  const [count, setCount] = useState<number | 'counting' | 'unknown'>('counting')
  const [deleting, setDeleting] = useState(false)

  useEffect(() => {
    let cancelled = false
    listEnvironmentSimulations(token, envId)
      .then((sims) => sims.length < LIST_LIMIT ? sims.filter((sim) => belongsTo(sim, target)).length : 'unknown' as const)
      .catch(() => 'unknown' as const)
      .then((next) => {
        if (!cancelled) setCount(next)
      })
    return () => {
      cancelled = true
    }
  }, [envId, target, token])

  const { label, noun, rest } = COPY[target.kind]
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => {
        if (!open && !deleting) onClose()
      }}
      title={`Delete ${noun}?`}
      description={`The ${noun} is removed for good, together with what depends on it.`}
      itemKind={label}
      itemName={target.name}
      consequence={`${experimentsSentence(count)} ${rest}`}
      confirmLabel={`Delete ${noun}`}
      confirmDisabled={count === 'counting'}
      confirmLoading={deleting}
      onConfirm={() => {
        setDeleting(true)
        void onConfirm().finally(onClose)
      }}
    />
  )
}
