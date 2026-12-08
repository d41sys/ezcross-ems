import type { Metadata } from 'next'

export const metadata: Metadata = {
  title: 'Forecasting | DigiRES',
  description:
    'Forecast tasks, their playground and run results.',
}

export default function ForecastingLayout({ children }: { children: React.ReactNode }) {
  return children
}
