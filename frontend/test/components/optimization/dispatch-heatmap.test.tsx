import { describe, it, expect } from 'vitest'
import { render } from '@testing-library/react'
import { DispatchHeatmap } from '@/components/optimization/dispatch-heatmap'
import type { HeatmapDataPoint } from '@/components/optimization/dispatch-heatmap'

describe('DispatchHeatmap', () => {
  const mockData: HeatmapDataPoint[] = Array.from({ length: 24 }, (_, i) => ({
    hour: i,
    asset: i % 2 === 0 ? 'Battery' : 'Grid',
    value: i % 2 === 0 ? 5.0 : -2.0,
  }))

  it('renders without crashing', () => {
    const { container } = render(<DispatchHeatmap data={mockData} />)
    expect(container).toBeTruthy()
  })

  it('displays chart container', () => {
    const { container } = render(<DispatchHeatmap data={mockData} />)
    expect(container.querySelector('div')).toBeInTheDocument()
  })

  it('handles empty data array', () => {
    const { container } = render(<DispatchHeatmap data={[]} />)
    expect(container).toBeTruthy()
  })

  it('renders with custom title', () => {
    const { container } = render(
      <DispatchHeatmap data={mockData} title="Power Flow" />
    )
    expect(container).toBeTruthy()
  })

  it('renders with custom height', () => {
    const { container } = render(
      <DispatchHeatmap data={mockData} height={500} />
    )
    expect(container).toBeTruthy()
  })
})
