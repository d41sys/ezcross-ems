'use client'

import { useEffect, useState } from 'react'
import { useSession } from 'next-auth/react'
import { getExperiment } from '@/lib/api/experiments'
import type { DispatchPoint } from './dispatch-chart'

type Row = Record<string, unknown>

/** Shown instead of the schedule when `useDispatch` gives `null`. */
export const DISPATCH_FAILED = 'The dispatch schedule of this run could not be loaded. Reload the page to try again.'

/**
 * Dispatch schedule of an optimisation run. Building series carry the per-asset columns (demand,
 * pv, gridImport, batteryCharge/batteryDischarge); every building is summed into one profile and
 * battery is net discharge − charge. Without building series the run-level `chartData` is used:
 * its per-asset columns when present (demand, pv, gridImport, battery), otherwise the aggregator's
 * net load. Rows carrying none of these give no schedule rather than a flat line of zeros.
 * `null` when the run could not be read.
 */
export function useDispatch(experimentId: number) {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const [dispatch, setDispatch] = useState<DispatchPoint[] | null>([])
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getExperiment(experimentId, token)
      .then(exp => {
        if (cancelled) return
        const results = exp.results as Row | null
        const buildingRows = Object.values((results?.buildingChartData as Record<string, Row[]> | undefined) ?? {}).filter(r => r.length > 0)
        const aggRows = (results?.chartData as Row[] | undefined) ?? []
        if (buildingRows.length > 0) {
          setDispatch(
            buildingRows[0].map((r, i) => {
              const sum = (key: string) => buildingRows.reduce((acc, rows) => acc + Number(rows[i]?.[key] ?? 0), 0)
              return { t: String(r.t ?? `${i}:00`), demand: sum('demand'), pv: sum('pv'), gridImport: sum('gridImport'), battery: sum('batteryDischarge') - sum('batteryCharge') }
            }),
          )
          return
        }
        setDispatch(
          aggRows.flatMap((r, i) => {
            const t = String(r.t ?? `${i}:00`)
            if (typeof r.demand === 'number') {
              return [{ t, demand: r.demand, pv: Number(r.pv ?? 0), gridImport: Number(r.gridImport ?? 0), battery: Number(r.battery ?? 0) }]
            }
            if (typeof r.netLoad === 'number') {
              return [{ t, demand: r.netLoad, pv: 0, gridImport: Number(r.substationImport ?? 0), battery: 0 }]
            }
            return []
          }),
        )
      })
      .catch(() => {
        if (!cancelled) setDispatch(null)
      })
    return () => {
      cancelled = true
    }
  }, [experimentId, token])
  return dispatch
}
