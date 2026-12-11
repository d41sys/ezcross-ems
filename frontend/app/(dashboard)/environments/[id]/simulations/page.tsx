import { type Metadata } from 'next'
import { SimulationsClient } from '@/components/simulations/simulations-client'

export const metadata: Metadata = {
  title: 'Simulations | DigiRES',
  description: 'Simulation runs of an energy environment and their results.',
}

interface SimulationsPageProps {
  params: Promise<{ id: string }>
  searchParams: Promise<{ simulationId?: string }>
}

export default async function SimulationsPage({ params, searchParams }: SimulationsPageProps) {
  const [{ id }, { simulationId }] = await Promise.all([params, searchParams])

  return <SimulationsClient envId={Number(id)} simulationId={simulationId} />
}
