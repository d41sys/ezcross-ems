import type { Metadata } from 'next'

export const metadata: Metadata = {
  title: 'Run results | DigiRES',
  description:
    'Results of a forecasting or optimisation run.',
}

export default function ExperimentLayout({ children }: { children: React.ReactNode }) {
  return children
}
