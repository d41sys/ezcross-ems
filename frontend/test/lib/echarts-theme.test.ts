import { describe, expect, it } from 'vitest'
import { buildDigiresTheme } from '@/lib/echarts-theme'
import { resolveChartTheme } from '@/hooks/use-chart-theme'

describe('buildDigiresTheme', () => {
  it('keeps the shadow axis pointer translucent so hovered bars stay visible', () => {
    // ECharts paints the shadow pointer above the series: an opaque fill hides the bars on hover.
    const color = buildDigiresTheme(resolveChartTheme()).tooltip.axisPointer.shadowStyle.color
    const alpha = Number(/^rgba\(.*,\s*([\d.]+)\)$/.exec(color)?.[1] ?? 1)
    expect(alpha).toBeLessThan(0.5)
  })
})
