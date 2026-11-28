import { render } from '@testing-library/react'
import { describe, expect, it, beforeEach } from 'vitest'

import { EChartsBase } from '@/components/charts/echarts-base'

describe('EChartsBase', () => {
  beforeEach(() => {
    Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
      configurable: true,
      value: 500,
    })
    Object.defineProperty(HTMLElement.prototype, 'clientHeight', {
      configurable: true,
      value: 300,
    })
  })

  it('renders without crashing', () => {
    const { container } = render(
      <EChartsBase
        option={{
          xAxis: { type: 'category', data: ['A', 'B', 'C'] },
          yAxis: { type: 'value' },
          series: [{ type: 'line', data: [1, 2, 3] }],
        }}
      />,
    )

    expect(container.firstChild).toBeTruthy()
  })
})
