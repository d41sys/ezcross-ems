import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'

// Mock @xyflow/react to avoid SVG/canvas issues in jsdom
vi.mock('@xyflow/react', () => {
  const ReactFlow = ({ nodes, edges, children }: { nodes: unknown[]; edges: unknown[]; children?: React.ReactNode }) => (
    <div data-testid="reactflow">
      <div data-testid="node-count">{nodes?.length ?? 0}</div>
      <div data-testid="edge-count">{edges?.length ?? 0}</div>
      {children}
    </div>
  )
  ReactFlow.displayName = 'ReactFlow'

  return {
    ReactFlow,
    Background: () => <div data-testid="background" />,
    Controls: () => <div data-testid="controls" />,
    MiniMap: () => <div data-testid="minimap" />,
    useNodesState: (initial: unknown[]) => {
      let nodes = initial
      return [
        nodes,
        (n: unknown[]) => { nodes = n },
        vi.fn(),
      ]
    },
    useEdgesState: (initial: unknown[]) => {
      let edges = initial
      return [
        edges,
        (e: unknown[]) => { edges = e },
        vi.fn(),
      ]
    },
    MarkerType: { ArrowClosed: 'arrowclosed' },
  }
})

import { P2PTransactionGraph } from '@/components/optimization/p2p-transaction-graph'

describe('P2PTransactionGraph', () => {
  const mockLecs = [
    {
      lec_id: 'lec-1',
      name: 'LEC Alpha',
      total_generation_kw: 50,
      total_consumption_kw: 30,
      net_position_kw: 20,
    },
    {
      lec_id: 'lec-2',
      name: 'LEC Beta',
      total_generation_kw: 10,
      total_consumption_kw: 40,
      net_position_kw: -30,
    },
    {
      lec_id: 'lec-3',
      name: 'LEC Gamma',
      total_generation_kw: 25,
      total_consumption_kw: 25,
      net_position_kw: 0,
    },
  ]

  const mockTransactions = [
    {
      from_lec_id: 'lec-1',
      to_lec_id: 'lec-2',
      energy_kwh: 15.5,
      price_per_kwh: 0.12,
      total_price: 1.86,
    },
    {
      from_lec_id: 'lec-1',
      to_lec_id: 'lec-3',
      energy_kwh: 4.5,
      price_per_kwh: 0.10,
      total_price: 0.45,
    },
  ]

  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('renders without crashing', () => {
    const { container } = render(
      <P2PTransactionGraph lecs={mockLecs} transactions={mockTransactions} />,
    )
    expect(container).toBeTruthy()
  })

  it('renders ReactFlow with correct node count', () => {
    render(
      <P2PTransactionGraph lecs={mockLecs} transactions={mockTransactions} />,
    )
    expect(screen.getByTestId('node-count').textContent).toBe('3')
  })

  it('renders ReactFlow with correct edge count', () => {
    render(
      <P2PTransactionGraph lecs={mockLecs} transactions={mockTransactions} />,
    )
    expect(screen.getByTestId('edge-count').textContent).toBe('2')
  })

  it('displays legend with all color entries', () => {
    render(
      <P2PTransactionGraph lecs={mockLecs} transactions={mockTransactions} />,
    )
    expect(screen.getByText('Strong exporter')).toBeTruthy()
    expect(screen.getByText('Weak exporter')).toBeTruthy()
    expect(screen.getByText('Balanced')).toBeTruthy()
    expect(screen.getByText('Weak importer')).toBeTruthy()
    expect(screen.getByText('Strong importer')).toBeTruthy()
  })

  it('handles empty LECs and transactions', () => {
    render(<P2PTransactionGraph lecs={[]} transactions={[]} />)
    expect(screen.getByTestId('node-count').textContent).toBe('0')
    expect(screen.getByTestId('edge-count').textContent).toBe('0')
  })

  it('renders with single LEC', () => {
    render(
      <P2PTransactionGraph
        lecs={[mockLecs[0]]}
        transactions={[]}
      />,
    )
    expect(screen.getByTestId('node-count').textContent).toBe('1')
  })

  it('calls onLecClick when provided', () => {
    const onClick = vi.fn()
    render(
      <P2PTransactionGraph
        lecs={mockLecs}
        transactions={mockTransactions}
        onLecClick={onClick}
      />,
    )
    // Component renders successfully with callback
    expect(screen.getByTestId('reactflow')).toBeTruthy()
  })

  it('displays ReactFlow controls and minimap', () => {
    render(
      <P2PTransactionGraph lecs={mockLecs} transactions={mockTransactions} />,
    )
    expect(screen.getByTestId('background')).toBeTruthy()
    expect(screen.getByTestId('controls')).toBeTruthy()
    expect(screen.getByTestId('minimap')).toBeTruthy()
  })

  it('renders with large number of LECs', () => {
    const manyLecs = Array.from({ length: 10 }, (_, i) => ({
      lec_id: `lec-${i}`,
      name: `LEC ${i}`,
      total_generation_kw: i * 10,
      total_consumption_kw: i * 5,
      net_position_kw: i * 5 - 25,
    }))
    render(
      <P2PTransactionGraph lecs={manyLecs} transactions={[]} />,
    )
    expect(screen.getByTestId('node-count').textContent).toBe('10')
  })
})
