import { describe, expect, it } from 'vitest'

import {
  buildVisualizationChartOption,
  type VisualizationSeriesSpec,
} from '@/lib/visualization-chart-options'

const SERIES: VisualizationSeriesSpec[] = [
  {
    name: 'PV Generation',
    data: [10, 12],
    color: '#8196ff',
    yAxisIndex: 0,
  },
  {
    name: 'SoC',
    data: [44, 46],
    color: '#7f8cff',
    yAxisIndex: 1,
  },
]

describe('buildVisualizationChartOption', () => {
  it('adds meaningful labels to both y-axes', () => {
    const option = buildVisualizationChartOption({
      labels: ['Jan', 'Feb'],
      series: SERIES,
    })

    const yAxes = Array.isArray(option.yAxis) ? option.yAxis : []

    expect(yAxes[0]).toMatchObject({
      name: 'Energy flow',
      position: 'left',
      axisLabel: { formatter: '{value} kW' },
    })
    expect(yAxes[1]).toMatchObject({
      name: 'Battery SoC',
      position: 'right',
      axisLabel: { formatter: '{value} %' },
    })
  })
  it('keeps a plain hover axis pointer without tooltip content', () => {
    const option = buildVisualizationChartOption({
      labels: ['Jan', 'Feb'],
      series: SERIES,
    })

    expect(option.tooltip).toEqual(expect.objectContaining({
      trigger: 'axis',
      showContent: false,
      axisPointer: expect.objectContaining({
        type: 'none',
      }),
    }))
  })

  it('disables ECharts symbols so hover points can be custom-rendered', () => {
    const option = buildVisualizationChartOption({
      labels: ['Jan', 'Feb'],
      series: SERIES,
    })

    const chartSeries = Array.isArray(option.series) ? option.series : []

    expect(chartSeries[0]).toMatchObject({
      showSymbol: false,
      symbol: 'none',
    })
  })

  it('maps typed series metadata to stepped, styled, and dual-axis options', () => {
    const option = buildVisualizationChartOption({
      labels: ['00:00', '01:00'],
      series: [
        {
          id: 'pv',
          name: 'Solar',
          data: [10, 12],
          color: 'var(--node-pv)',
          unit: 'kW',
          axis: 'power',
          yAxisIndex: 0,
          areaOpacity: 0.16,
          step: 'end',
        },
        {
          id: 'soe',
          name: 'SoE',
          data: [44, 46],
          color: 'var(--node-bess)',
          unit: '%',
          axis: 'state',
          yAxisIndex: 1,
          dashed: true,
        },
      ],
      selected: { pv: true, soe: false },
    })
    const chartSeries = Array.isArray(option.series) ? option.series : []
    expect(chartSeries[0]).toMatchObject({
      id: 'pv',
      yAxisIndex: 0,
      step: 'end',
      symbol: 'none',
      showSymbol: false,
      data: [10, 12],
      areaStyle: { opacity: 0.16 },
    })
    expect(chartSeries[1]).toMatchObject({
      id: 'soe',
      yAxisIndex: 1,
      data: [null, null],
      lineStyle: { type: 'dashed' },
    })
    expect(chartSeries[0]).toHaveProperty('markLine')
  })

})
