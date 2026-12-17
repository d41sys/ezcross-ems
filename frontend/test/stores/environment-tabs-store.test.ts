import { beforeEach, describe, expect, it } from 'vitest'

import { resourceOf, useEnvironmentTabsStore } from '@/stores/environment-tabs-store'

const store = useEnvironmentTabsStore

describe('resourceOf', () => {
  it('names the resource behind a library page, with or without a query, and nothing else', () => {
    expect(resourceOf('/dashboard/library/datasets')).toBe('datasets')
    expect(resourceOf('/dashboard/library/documents?tab=compliance')).toBe('documents')
    expect(resourceOf('/dashboard/library/forecasting-algorithms')).toBe('forecasting-algorithms')
    expect(resourceOf('/dashboard/tariffs')).toBe('tariffs')
    expect(resourceOf('/dashboard/market-prices?zone=NL')).toBe('market-prices')
    expect(resourceOf('/dashboard/analytics-studio')).toBe('analytics-studio')
    expect(resourceOf('/dashboard/ancillary-markets')).toBe('ancillary-markets')
    expect(resourceOf('/dashboard/library')).toBeNull()
    expect(resourceOf('/dashboard/library/toString')).toBeNull()
    expect(resourceOf('/dashboard/settings')).toBeNull()
  })
})

describe('environment tabs store: resource tabs', () => {
  beforeEach(() => {
    store.setState({ owner: '1', tabs: [], resources: [], active: null, homePath: '/optimization' })
  })

  it('opens a resource tab once, in the order opened, and leaves Home and environment tabs alone', () => {
    store.getState().visit('/environments/12')
    store.getState().visit('/dashboard/library/documents')
    store.getState().visit('/dashboard/library/datasets')
    store.getState().visit('/dashboard/library/documents')

    const state = store.getState()
    expect(state.resources).toEqual(['documents', 'datasets'])
    expect(state.tabs).toEqual([{ id: 12, path: '/environments/12' }])
    expect(state.homePath).toBe('/optimization')
    // A resource tab is not an environment: a run page opened next is not pulled into the environment's tab.
    expect(state.active).toBeNull()
  })

  it('closes a resource tab without touching the others', () => {
    store.setState({ resources: ['datasets', 'documents'] })

    store.getState().closeResource('datasets')

    expect(store.getState().resources).toEqual(['documents'])
  })

  it("starts another account's tabs empty, resources included", () => {
    store.setState({ resources: ['datasets'], tabs: [{ id: 12, path: '/environments/12' }] })

    store.getState().claim('2')

    expect(store.getState()).toMatchObject({ owner: '2', resources: [], tabs: [] })
  })
})
