import { render, screen } from '@testing-library/react'
import type { ComponentProps } from 'react'
import { describe, expect, it, vi } from 'vitest'

vi.mock('@xyflow/react', () => ({
  Handle: ({ id, position, type }: { id: string; position: string; type: string }) => (
    <div data-handle-id={id} data-position={position} data-testid="flow-handle" data-type={type} />
  ),
  Position: {
    Left: 'left',
  },
}))

import { LecNode } from '@/components/energy-system/nodes/lec-node'

function makeLecNodeProps(buildingCount: number): ComponentProps<typeof LecNode> {
  return {
    id: 'lec-7',
    data: { label: 'Community A', lecId: 7, buildingCount },
    selected: false,
  } as unknown as ComponentProps<typeof LecNode>
}

describe('LecNode', () => {
  it('renders as an energy node card instead of the old circle marker', () => {
    const { container } = render(
      <LecNode {...makeLecNodeProps(2)} />,
    )

    expect(screen.getByText('Community A')).toBeInTheDocument()
    expect(screen.getByText('Members')).toBeInTheDocument()
    expect(screen.getByText('2 buildings')).toBeInTheDocument()
    expect(screen.queryByText('2b')).not.toBeInTheDocument()
    expect(container.querySelector('[class*="w-[200px]"]')).toBeTruthy()
  })

  it('keeps the electricity input handle for grid-to-LEC edges', () => {
    render(
      <LecNode {...makeLecNodeProps(1)} />,
    )

    expect(screen.getByTestId('flow-handle')).toHaveAttribute('data-handle-id', 'elec-in')
    expect(screen.getByTestId('flow-handle')).toHaveAttribute('data-type', 'target')
    expect(screen.getByTestId('flow-handle')).toHaveAttribute('data-position', 'left')
  })
})
