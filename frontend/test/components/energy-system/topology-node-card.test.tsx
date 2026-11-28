import { describe, expect, it } from 'vitest'

import { TOPOLOGY_NODE_TYPE_STYLES } from '@/components/energy-system/topology-node-card'

describe('TopologyNodeCard visual contract', () => {
  it('uses token-backed indicator classes instead of raw color literals', () => {
    const serialized = JSON.stringify(TOPOLOGY_NODE_TYPE_STYLES)

    expect(serialized).not.toMatch(/#[0-9a-fA-F]{3,8}/)
  })
})
