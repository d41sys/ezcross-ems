import { ResultsLoadingShell } from '@/components/layout'

export default function Loading() {
  return <ResultsLoadingShell label="Loading optimization run" back={{ href: '/optimization', label: 'Optimization' }} kpis={4} />
}
