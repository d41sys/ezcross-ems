'use client'

/**
 * Optimization — feature store (spec §5).
 *
 * Owns all state that must survive Setup → Results → "Back to configuration"
 * and the shared list↔compare selection. Zustand, scoped to this feature;
 * the existing Experiments feature is untouched ("build alongside" decision).
 *
 * Reset rules (spec §5.2) are enforced in the actions:
 *  - setSite        → selId='env' (dataTab deliberately NOT reset)
 *  - selectNode     → dataTab='historical'
 */

import { create } from 'zustand'

import {
  DEFAULT_FORECAST_MODEL,
  DEFAULT_MIP_GAP,
  DEFAULT_SITE,
  type Objective,
  type SiteId,
} from '@/lib/experiments/fixtures'
import type { OptimizationForecastSources } from '@/lib/api/forecast-tasks'


export type DataTab = 'historical' | 'api' | 'file' | 'forecast'
type ResTab = 'overview' | 'xai'

export interface ExperimentsV2State {
  /** Setup — selector state (every SegControl is live) */
  weather: string
  privacy: string
  allocation: string
  horizon: string
  resolution: string
  /** Setup — selected environment (real DB id) */
  envId: number | null
  site: SiteId
  selId: string
  dataTab: DataTab
  optObj: Objective
  fcReview: boolean
  fcModel: string
  uncert: boolean
  solver: string
  mipGap: string
  fcHorizon: string
  fcValidation: string
  fcWeather: string
  advOpen: boolean
  /** Flat edits map — every prefilled input is controlled through this (§5.3). */
  edits: Record<string, string>
  /** Run simulation */
  running: boolean
  progress: number
  phase: string
  /** Results */
  resTab: ResTab
  /** Shared list ↔ compare selection — real experiment ids */
  compareSel: number[]
  /** Toast is fired via sonner; this flag marks "just completed a run". */
  justRan: boolean
  forecastSources: OptimizationForecastSources
  setForecastSource: (role: keyof OptimizationForecastSources, id?: number) => void

  setEnvId: (id: number | null) => void
  setSite: (site: SiteId) => void
  selectNode: (id: string) => void
  setDataTab: (tab: DataTab) => void
  setObj: (obj: Objective) => void
  setFcModel: (m: string) => void
  setFcHorizon: (h: string) => void
  setFcValidation: (v: string) => void
  setFcWeather: (w: string) => void
  setUncert: (u: boolean) => void
  setSolver: (s: string) => void
  setMipGap: (gap: string) => void
  setWeather: (w: string) => void
  setPrivacy: (p: string) => void
  setAllocation: (a: string) => void
  setHorizon: (h: string) => void
  setResolution: (r: string) => void
  setAdvOpen: (open: boolean) => void
  setEdit: (key: string, value: string) => void
  setResTab: (t: ResTab) => void
  toggleCompare: (id: number) => void
  setCompareSel: (ids: number[]) => void
  setRunning: (running: boolean, progress?: number, phase?: string) => void
  markRan: (ran: boolean) => void
  /** Full reset for leaving setup (keeps compareSel — it's cross-view). */
  resetSetup: () => void
}

export const useExperimentsV2 = create<ExperimentsV2State>((set, get) => ({
  weather: 'knmi',
  privacy: 'onsite',
  allocation: 'stacking',
  envId: null,
  horizon: 'day',
  resolution: 'hourly',
  site: DEFAULT_SITE,
  selId: 'env',
  dataTab: 'historical',
  optObj: 'cost',
  fcReview: false,
  fcModel: DEFAULT_FORECAST_MODEL,
  uncert: true,
  solver: 'metalearn',
  mipGap: DEFAULT_MIP_GAP,
  fcHorizon: '24h',
  fcValidation: '30d',
  fcWeather: 'off',
  advOpen: false,
  edits: {},
  running: false,
  progress: 0,
  phase: '',
  resTab: 'overview',
  compareSel: [],
  justRan: false,

  forecastSources: {},
  setForecastSource: (role, id) =>
    set((s) => ({
      forecastSources: { ...s.forecastSources, [role]: id },
    })),
  setEnvId: (id) => set({ envId: id, selId: 'env', fcReview: false }),
  setSite: (site) => set({ site, selId: 'env', fcReview: false }),
  selectNode: (id) =>
    set({ selId: id, fcReview: false, dataTab: 'historical' }),
  setDataTab: (tab) => set({ dataTab: tab, fcReview: false }),
  setObj: (obj) => set({ optObj: obj }),
  setFcModel: (m) => set({ fcModel: m }),
  setFcHorizon: (h) => set({ fcHorizon: h }),
  setFcValidation: (v) => set({ fcValidation: v }),
  setFcWeather: (w) => set({ fcWeather: w }),
  setUncert: (u) => set({ uncert: u }),
  setSolver: (s) => set({ solver: s }),
  setMipGap: (gap) => set({ mipGap: gap }),
  setWeather: (w) => set({ weather: w }),
  setPrivacy: (p) => set({ privacy: p }),
  setAllocation: (a) => set({ allocation: a }),
  setHorizon: (h) => set({ horizon: h }),
  setResolution: (r) => set({ resolution: r }),
  setAdvOpen: (open) => set({ advOpen: open }),
  setEdit: (key, value) =>
    set((s) => ({ edits: { ...s.edits, [key]: value } })),
  setResTab: (t) => set({ resTab: t }),
  setCompareSel: (ids) => set({ compareSel: ids }),
  toggleCompare: (id) => {
    const sel = get().compareSel
    set({
      compareSel: sel.includes(id)
        ? sel.filter((x) => x !== id)
        : [...sel, id],
    })
  },
  setRunning: (running, progress = 0, phase = '') =>
    set({ running, progress, phase }),
  markRan: (ran) => set({ justRan: ran }),
  resetSetup: () =>
    set({
      envId: null,
      site: DEFAULT_SITE,
      selId: 'env',
      dataTab: 'historical',
      optObj: 'cost',
      fcReview: false,
      fcModel: DEFAULT_FORECAST_MODEL,
      uncert: true,
      solver: 'metalearn',
      mipGap: DEFAULT_MIP_GAP,
      fcHorizon: '24h',
      fcValidation: '30d',
      fcWeather: 'off',
      advOpen: false,
      edits: {},
      running: false,
      progress: 0,
      phase: '',
    }),
}))

