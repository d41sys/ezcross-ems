'use client'

import { memo } from 'react'
import { Text } from '@/components/ui'
import type { NodeProps } from '@xyflow/react'

interface ZoneBoundaryData {
  zoneName: string
  bgColor: string
  borderColor: string
  labelColor: string
}

export const ZoneBoundaryNode = memo(function ZoneBoundaryNode({ data }: NodeProps) {
  const d = data as unknown as ZoneBoundaryData

  return (
    <div
      style={{
        width: '100%',
        height: '100%',
        borderRadius: 20,
        border: `1.5px solid ${d.borderColor}`,
        background: d.bgColor,
        pointerEvents: 'none',
        position: 'relative',
      }}
    >
      <Text
        as="div"
        variant="eyebrow"
        align="center"
        className="pointer-events-none absolute inset-x-0 bottom-3.5 select-none"
        style={{ color: d.labelColor }}
      >
        {d.zoneName}
      </Text>
    </div>
  )
})
