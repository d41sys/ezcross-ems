// Isolated from browser matcher types by tsconfig.unit.json.
import '@testing-library/jest-dom/vitest'
import { vi } from 'vitest'
import React from 'react'

// Force UTC timezone for consistent date/time tests across environments
process.env.TZ = 'UTC'

// Force en-US locale for consistent date formatting across environments
process.env.LANG = 'en_US.UTF-8'
process.env.LC_ALL = 'en_US.UTF-8'

// Mock window.matchMedia for jsdom
Object.defineProperty(window, 'matchMedia', {
  writable: true,
  value: vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })),
})

// Mock IntersectionObserver for jsdom
class MockIntersectionObserver {
  observe = vi.fn()
  unobserve = vi.fn()
  disconnect = vi.fn()
  constructor(callback: IntersectionObserverCallback, options?: IntersectionObserverInit) {
    void callback
    void options
  }
}
global.IntersectionObserver = MockIntersectionObserver as unknown as typeof IntersectionObserver

// Mock ResizeObserver for jsdom
class MockResizeObserver {
  observe = vi.fn()
  unobserve = vi.fn()
  disconnect = vi.fn()
  constructor(callback: ResizeObserverCallback) {
    void callback
  }
}
global.ResizeObserver = MockResizeObserver as unknown as typeof ResizeObserver

// Mock HTMLCanvasElement.getContext for chart rendering (ECharts, React Flow)
// This prevents "getContext is not a function" errors in CI environments
HTMLCanvasElement.prototype.getContext = vi.fn((contextType: string) => {
  if (contextType === '2d') {
    return {
      canvas: {
        width: 500,
        height: 300,
        style: {},
      },
      clearRect: vi.fn(),
      fillRect: vi.fn(),
      strokeRect: vi.fn(),
      rect: vi.fn(),
      beginPath: vi.fn(),
      closePath: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      arc: vi.fn(),
      arcTo: vi.fn(),
      quadraticCurveTo: vi.fn(),
      bezierCurveTo: vi.fn(),
      ellipse: vi.fn(),
      fill: vi.fn(),
      stroke: vi.fn(),
      clip: vi.fn(),
      isPointInPath: vi.fn(() => false),
      isPointInStroke: vi.fn(() => false),
      save: vi.fn(),
      restore: vi.fn(),
      translate: vi.fn(),
      scale: vi.fn(),
      rotate: vi.fn(),
      transform: vi.fn(),
      setTransform: vi.fn(),
      resetTransform: vi.fn(),
      fillText: vi.fn(),
      strokeText: vi.fn(),
      measureText: vi.fn((text: string) => ({
        width: text.length * 7,
        actualBoundingBoxLeft: 0,
        actualBoundingBoxRight: text.length * 7,
        actualBoundingBoxAscent: 10,
        actualBoundingBoxDescent: 2,
        fontBoundingBoxAscent: 12,
        fontBoundingBoxDescent: 3,
        emHeightAscent: 10,
        emHeightDescent: 2,
        hangingBaseline: 8,
        alphabeticBaseline: 0,
        ideographicBaseline: -2,
      })),
      drawImage: vi.fn(),
      createImageData: vi.fn(() => ({
        width: 0,
        height: 0,
        data: new Uint8ClampedArray(),
      })),
      getImageData: vi.fn(() => ({
        width: 0,
        height: 0,
        data: new Uint8ClampedArray(),
      })),
      putImageData: vi.fn(),
      createLinearGradient: vi.fn(() => ({
        addColorStop: vi.fn(),
      })),
      createRadialGradient: vi.fn(() => ({
        addColorStop: vi.fn(),
      })),
      createPattern: vi.fn(() => null),
      createConicGradient: vi.fn(() => ({
        addColorStop: vi.fn(),
      })),
      getLineDash: vi.fn(() => []),
      setLineDash: vi.fn(),
      getContextAttributes: vi.fn(() => ({
        alpha: true,
        desynchronized: false,
      })),
      globalAlpha: 1,
      globalCompositeOperation: 'source-over',
      imageSmoothingEnabled: true,
      imageSmoothingQuality: 'low' as ImageSmoothingQuality,
      filter: 'none',
      fillStyle: '#000',
      strokeStyle: '#000',
      lineWidth: 1,
      lineCap: 'butt' as CanvasLineCap,
      lineJoin: 'miter' as CanvasLineJoin,
      miterLimit: 10,
      lineDashOffset: 0,
      shadowOffsetX: 0,
      shadowOffsetY: 0,
      shadowBlur: 0,
      shadowColor: 'transparent',
      font: '10px sans-serif',
      textAlign: 'start' as CanvasTextAlign,
      textBaseline: 'alphabetic' as CanvasTextBaseline,
      direction: 'ltr' as CanvasDirection,
    } as unknown as CanvasRenderingContext2D
  }
  return null
}) as unknown as HTMLCanvasElement['getContext']

// Mock HTMLCanvasElement methods that might be called
HTMLCanvasElement.prototype.toDataURL = vi.fn(() => 'data:image/png;base64,mock')
HTMLCanvasElement.prototype.toBlob = vi.fn((callback: BlobCallback) => {
  callback(new Blob(['mock'], { type: 'image/png' }))
})

// jsdom lacks Element.scrollIntoView, which Radix Select calls when opening.
HTMLElement.prototype.scrollIntoView = vi.fn()

// Set default element dimensions for chart rendering
Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
  configurable: true,
  value: 500,
})
Object.defineProperty(HTMLElement.prototype, 'clientHeight', {
  configurable: true,
  value: 300,
})
vi.mock('echarts', () => ({
  init: vi.fn(() => ({
    setOption: vi.fn(),
    resize: vi.fn(),
    dispose: vi.fn(),
    // EChartsBase binds every `onEvents` handler through chart.on.
    on: vi.fn(),
    off: vi.fn(),
    // EnergyTimeSeriesChart binds zrender hover events and draws its hover graphic once the chart is ready.
    getZr: vi.fn(() => ({ on: vi.fn() })),
    getDom: vi.fn(() => document.createElement('div')),
    getHeight: vi.fn(() => 300),
    isDisposed: vi.fn(() => false),
    containPixel: vi.fn(() => false),
    convertToPixel: vi.fn(() => null),
    convertFromPixel: vi.fn(() => null),
  })),
}))

vi.mock('echarts-for-react', () => ({
  default: ({
    option,
    style,
    replaceMerge,
  }: {
    option: unknown
    style?: React.CSSProperties
    replaceMerge?: string[]
  }) =>
    React.createElement('div', {
      'data-testid': 'echarts',
      'data-option': JSON.stringify(option),
      'data-replace-merge': JSON.stringify(replaceMerge ?? null),
      style,
    }),
}))
