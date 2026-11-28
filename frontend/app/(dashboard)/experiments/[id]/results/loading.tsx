import { ResultsLoadingShell } from '@/components/layout'

export default function ResultsLoading() {
  return <ResultsLoadingShell label="Loading run" back={{ href: '/forecasting', label: 'Forecasting' }} />
}
