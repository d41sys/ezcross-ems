import type { ReactNode } from 'react'
import { Background, BackgroundVariant, ReactFlow, ReactFlowProvider, type Edge, type Node } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { EDGE_TYPES, NODE_TYPES } from '../flow-constants'

interface FlowCanvasProps {
  nodes: Node[]
  edges?: Edge[]
  width?: number | string
  height?: number
  children?: ReactNode
}

/**
 * Minimal read-only React Flow canvas using the real energy-system node and
 * edge registries, so node/edge stories render exactly as on the editor.
 */
export function FlowCanvas({ nodes, edges = [], width = '100%', height = 420, children }: FlowCanvasProps) {
  return (
    <div
      style={{ width, height }}
      className="overflow-hidden rounded-token-lg border border-(--border-subtle) bg-(--surface-canvas)"
    >
      <ReactFlowProvider>
        <ReactFlow
          defaultNodes={nodes}
          defaultEdges={edges}
          nodeTypes={NODE_TYPES}
          edgeTypes={EDGE_TYPES}
          fitView
          fitViewOptions={{ padding: 0.3, maxZoom: 1 }}
          proOptions={{ hideAttribution: true }}
        >
          <Background variant={BackgroundVariant.Dots} gap={16} size={1} color="var(--border-default)" />
          {children}
        </ReactFlow>
      </ReactFlowProvider>
    </div>
  )
}
