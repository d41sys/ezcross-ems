'use client'

import { createContext, useContext, useState, type Dispatch, type ReactNode, type SetStateAction } from 'react'
import type { ChartZoomWindow } from '@/lib/visualization-utils'

/** `day` shows a single day; `year` shows the full sample range with a zoom slider. */
export type EnergyTimeSeriesView = 'day' | 'year'
export type ChartCursor = { key: string; index: number; active: boolean }
export type KeyedZoom = ChartZoomWindow & { key: string }

interface ChartTime {
  day: number
  view: EnergyTimeSeriesView
  cursor: ChartCursor | null
  zoom: KeyedZoom | null
}

const INITIAL_TIME: ChartTime = { day: 0, view: 'day', cursor: null, zoom: null }
const Context = createContext<[ChartTime, Dispatch<SetStateAction<ChartTime>>] | null>(null)

/** Scope interactive time controls to the charts for one result. */
export function EnergyTimeSeriesLink({ children }: { children: ReactNode }) {
  const time = useState(INITIAL_TIME)
  return <Context.Provider value={time}>{children}</Context.Provider>
}

export function useEnergyTimeSeriesLink() {
  return useContext(Context)
}
