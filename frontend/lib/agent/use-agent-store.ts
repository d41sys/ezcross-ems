'use client'

import { createContext, useContext, useSyncExternalStore } from 'react'
import type { AgentSnapshot, AgentStore } from './store'

export const AgentStoreContext = createContext<AgentStore | null>(null)

/**
 * Subscribes to a slice of the agent snapshot. `selector` must return a value
 * that is reference-stable while its inputs are (e.g. `s => s.entries`);
 * derived objects re-render on every commit.
 */
export function useAgentStore<T>(selector: (snapshot: AgentSnapshot) => T, store?: AgentStore): T {
  const contextStore = useContext(AgentStoreContext)
  const active = store ?? contextStore
  if (!active) throw new Error('useAgentStore requires an AgentStoreContext provider or an explicit store')
  return useSyncExternalStore(
    active.subscribe,
    () => selector(active.getSnapshot()),
    () => selector(active.getSnapshot()),
  )
}
